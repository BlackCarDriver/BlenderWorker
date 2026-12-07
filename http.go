package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"log"
	"mime"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"time"
)

type app struct {
	store     *store
	data      string
	eventsHub *eventHub
}

var slugRE = regexp.MustCompile(`^[a-z0-9]+(-[a-z0-9]+)*$`)
var keyRE = regexp.MustCompile(`^[0-9a-f]{24}$`)
var files = map[string]string{
	"model.glb": "model/gltf-binary", "model.blend": "application/octet-stream", "build.py": "text/plain; charset=utf-8", "build.log": "text/plain; charset=utf-8",
	"front.png": "image/png", "side.png": "image/png", "three-quarter.png": "image/png", "back.png": "image/png",
	"contact-sheet.png": "image/png",
}

func (a *app) routes() http.Handler {
	mux := http.NewServeMux()
	static, _ := fs.Sub(web, "web")
	mux.Handle("GET /{$}", http.FileServerFS(static))
	for _, file := range []string{"app.js", "styles.css", "model-viewer-4.0.0.min.js"} {
		mux.Handle("GET /"+file, http.FileServerFS(static))
	}
	mux.HandleFunc("GET /api/healthz", func(w http.ResponseWriter, r *http.Request) { reply(w, 200, map[string]string{"status": "ok"}) })
	mux.HandleFunc("GET /api/events", a.events)
	mux.HandleFunc("GET /api/projects", a.listProjects)
	mux.HandleFunc("POST /api/projects", a.createProject)
	mux.HandleFunc("GET /api/projects/{slug}", a.getProject)
	mux.HandleFunc("GET /api/projects/{slug}/revisions", a.listRevisions)
	mux.HandleFunc("POST /api/projects/{slug}/revisions", a.createRevision)
	mux.HandleFunc("GET /api/projects/{slug}/revisions/{version}", a.getRevision)
	mux.HandleFunc("POST /api/projects/{slug}/revisions/{version}/artifacts", a.submitArtifacts)
	mux.HandleFunc("POST /api/projects/{slug}/revisions/{version}/fail", a.failRevision)
	mux.HandleFunc("POST /api/projects/{slug}/revisions/{version}/restore", a.restoreRevision)
	mux.HandleFunc("DELETE /api/projects/{slug}", a.deleteProject)
	mux.HandleFunc("DELETE /api/projects/{slug}/revisions/{version}", a.deleteRevision)
	mux.HandleFunc("GET /models/{slug}/{version}/{name}", a.serveArtifact)
	mux.HandleFunc("GET /api/projects/{slug}/draft", a.getDraft)
	mux.HandleFunc("GET /draft/{slug}/{name}", a.serveDraft)
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		host := r.Host
		if h, _, err := net.SplitHostPort(host); err == nil {
			host = h
		}
		if !loopback(strings.Trim(host, "[]")) {
			http.Error(w, "loopback host required", 403)
			return
		}
		if r.Method != http.MethodGet && r.Method != http.MethodHead {
			origin, site := r.Header.Get("Origin"), r.Header.Get("Sec-Fetch-Site")
			// The page itself may only restore and delete, and only from its own
			// origin; everything else counts as a cross-site write.
			browserAction := r.Method == http.MethodDelete || strings.HasSuffix(r.URL.Path, "/restore")
			if (origin != "" || site != "") && (!browserAction || origin != "http://"+r.Host || (site != "" && site != "same-origin")) {
				http.Error(w, "browser writes are limited to same-origin restore/delete", 403)
				return
			}
		}
		w.Header().Set("X-Content-Type-Options", "nosniff")
		w.Header().Set("Cross-Origin-Resource-Policy", "same-origin")
		w.Header().Set("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self' data: blob:; worker-src 'self' blob:; frame-ancestors 'none'; object-src 'none'; base-uri 'none'")
		if strings.HasPrefix(r.URL.Path, "/api/") {
			w.Header().Set("Cache-Control", "no-store")
		}
		mux.ServeHTTP(w, r)
	})
}
func reply(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}
func problem(w http.ResponseWriter, status int, message string) {
	reply(w, status, map[string]string{"error": message})
}

// storeError maps the store's error kinds onto HTTP statuses. A *storeError
// carries the message the user should see.
func storeFailure(w http.ResponseWriter, err error) {
	var se *fault
	status := 500
	switch {
	case errors.As(err, &se):
		switch se.kind {
		case errNotFound:
			status = 404
		case errConflict, errDuplicate:
			status = 409
		}
	case errors.Is(err, errNotFound):
		status = 404
		err = &fault{kind: errNotFound, msg: "未找到项目或版本"}
	case errors.Is(err, errDuplicate):
		status = 409
		err = &fault{kind: errDuplicate, msg: "记录已存在，请刷新后重试"}
	}
	if status == 500 {
		log.Printf("store operation failed: %v", err)
		problem(w, 500, "存储操作失败")
		return
	}
	problem(w, status, err.Error())
}
func readJSON(w http.ResponseWriter, r *http.Request, v any) bool {
	kind, _, _ := mime.ParseMediaType(r.Header.Get("Content-Type"))
	if kind != "application/json" {
		problem(w, 415, "需要 application/json")
		return false
	}
	d := json.NewDecoder(http.MaxBytesReader(w, r.Body, 64<<10))
	d.DisallowUnknownFields()
	var extra any
	if d.Decode(v) != nil || d.Decode(&extra) != io.EOF {
		problem(w, 400, "无效 JSON")
		return false
	}
	return true
}
func (a *app) listProjects(w http.ResponseWriter, r *http.Request) {
	p, err := a.store.listProjects()
	if err != nil {
		storeFailure(w, err)
		return
	}
	reply(w, 200, p)
}
func (a *app) createProject(w http.ResponseWriter, r *http.Request) {
	var req CreateProjectRequest
	if !readJSON(w, r, &req) {
		return
	}
	req.Name = strings.TrimSpace(req.Name)
	if !slugRE.MatchString(req.Slug) || len(req.Slug) > 64 || req.Name == "" || len(req.Name) > 300 || len(req.Description) > 8000 {
		problem(w, 400, "请提供项目名称和合法的英文 slug，例如 roman-soldier")
		return
	}
	p, err := a.store.createProject(req)
	if err != nil {
		storeFailure(w, err)
		return
	}
	a.eventsHub.emit(p.Slug, "project_created", 0)
	reply(w, 201, p)
}
func (a *app) project(w http.ResponseWriter, r *http.Request) (Project, bool) {
	slug := r.PathValue("slug")
	if len(slug) > 64 || !slugRE.MatchString(slug) {
		problem(w, 400, "无效项目 slug")
		return Project{}, false
	}
	p, err := a.store.project(slug)
	if err != nil {
		storeFailure(w, err)
		return Project{}, false
	}
	return p, true
}
func (a *app) getProject(w http.ResponseWriter, r *http.Request) {
	p, ok := a.project(w, r)
	if !ok {
		return
	}
	p, err := a.store.current(p)
	if err != nil {
		storeFailure(w, err)
		return
	}
	reply(w, 200, p)
}
func (a *app) listRevisions(w http.ResponseWriter, r *http.Request) {
	p, ok := a.project(w, r)
	if !ok {
		return
	}
	rs, err := a.store.listRevisions(p.Slug)
	if err != nil {
		storeFailure(w, err)
		return
	}
	reply(w, 200, rs)
}
func (a *app) createRevision(w http.ResponseWriter, r *http.Request) {
	p, ok := a.project(w, r)
	if !ok {
		return
	}
	var req CreateRevisionRequest
	if !readJSON(w, r, &req) {
		return
	}
	req.Instruction = strings.TrimSpace(req.Instruction)
	if req.Instruction == "" || len(req.Instruction) > 16000 || req.BaseVersion < 0 {
		problem(w, 400, "需提供修改要求和有效的基础版本")
		return
	}
	base := req.BaseVersion
	if base == 0 {
		p, err := a.store.current(p)
		if err != nil {
			storeFailure(w, err)
			return
		}
		base = p.CurrentRevision
	}
	if base > 0 {
		parent, err := a.store.revision(p.Slug, base)
		if err != nil {
			if errors.Is(err, errNotFound) {
				problem(w, 400, "基础版本必须存在且可预览")
				return
			}
			storeFailure(w, err)
			return
		}
		if parent.Status != "ready" {
			problem(w, 400, "基础版本必须存在且可预览")
			return
		}
	}
	rev, err := a.store.createRevision(p.Slug, base, req.Instruction)
	if err != nil {
		storeFailure(w, err)
		return
	}
	a.eventsHub.emit(p.Slug, "revision_created", rev.Version)
	reply(w, 201, rev)
}
func (a *app) get(w http.ResponseWriter, r *http.Request) (Revision, bool) {
	version, err := strconv.Atoi(r.PathValue("version"))
	if err != nil || version < 1 {
		problem(w, 400, "无效版本号")
		return Revision{}, false
	}
	p, ok := a.project(w, r)
	if !ok {
		return Revision{}, false
	}
	rev, err := a.store.revision(p.Slug, version)
	if err != nil {
		storeFailure(w, err)
		return Revision{}, false
	}
	return rev, true
}
func (a *app) getRevision(w http.ResponseWriter, r *http.Request) {
	if rev, ok := a.get(w, r); ok {
		reply(w, 200, rev)
	}
}
func (a *app) failRevision(w http.ResponseWriter, r *http.Request) {
	rev, ok := a.get(w, r)
	if !ok {
		return
	}
	var req struct {
		Error string `json:"error"`
	}
	if !readJSON(w, r, &req) {
		return
	}
	req.Error = strings.TrimSpace(req.Error)
	if req.Error == "" || len(req.Error) > 8000 {
		problem(w, 400, "请提供失败原因")
		return
	}
	updated, err := a.store.fail(rev.ProjectID, rev.Version, req.Error)
	if err != nil {
		storeFailure(w, err)
		return
	}
	reply(w, 200, updated)
	a.eventsHub.emit(rev.ProjectID, "revision_failed", rev.Version)
}

// restoreRevision creates a new ready revision that points at immutable files
// from an earlier ready revision. The source record is never modified.
func (a *app) restoreRevision(w http.ResponseWriter, r *http.Request) {
	source, ok := a.get(w, r)
	if !ok {
		return
	}
	if source.Status != "ready" || !keyRE.MatchString(source.ArtifactKey) {
		problem(w, 409, "只能回退到可预览版本")
		return
	}
	if info, err := os.Stat(filepath.Join(a.data, source.ArtifactKey, "model.glb")); err != nil || !info.Mode().IsRegular() {
		problem(w, 409, "原版 GLB 文件缺失，无法恢复")
		return
	}
	rev, err := a.store.insertCopy(source.ProjectID, source, fmt.Sprintf("恢复到 v%03d", source.Version))
	if err != nil {
		storeFailure(w, err)
		return
	}
	a.eventsHub.emit(source.ProjectID, "revision_ready", rev.Version)
	reply(w, 201, rev)
}

// deleteProject removes a project, every version record and any artifact
// directory nothing else references. The slug has to be repeated in ?confirm=
// so a stale command cannot wipe a project by accident.
func (a *app) deleteProject(w http.ResponseWriter, r *http.Request) {
	p, ok := a.project(w, r)
	if !ok {
		return
	}
	if r.URL.Query().Get("confirm") != p.Slug {
		problem(w, 400, "删除项目需要在 confirm 参数里重复一次 slug")
		return
	}
	report, err := a.store.deleteProject(p.Slug, r.URL.Query().Get("dry") == "1")
	if err != nil {
		storeFailure(w, err)
		return
	}
	if !report.DryRun {
		a.eventsHub.emit(p.Slug, "project_deleted", 0)
	}
	reply(w, 200, report)
}

// deleteRevision drops one version. It refuses a pending one: the upload in
// flight would write into a directory no record points at.
func (a *app) deleteRevision(w http.ResponseWriter, r *http.Request) {
	rev, ok := a.get(w, r)
	if !ok {
		return
	}
	report, err := a.store.deleteRevision(rev.ProjectID, rev.Version, r.URL.Query().Get("dry") == "1")
	if err != nil {
		storeFailure(w, err)
		return
	}
	if !report.DryRun {
		a.eventsHub.emit(rev.ProjectID, "revision_deleted", rev.Version)
	}
	reply(w, 200, report)
}

func (a *app) serveArtifact(w http.ResponseWriter, r *http.Request) {
	name := r.PathValue("name")
	kind, ok := files[name]
	if !ok {
		http.NotFound(w, r)
		return
	}
	rev, ok := a.get(w, r)
	if !ok {
		return
	}
	if rev.Status != "ready" || !keyRE.MatchString(rev.ArtifactKey) {
		http.NotFound(w, r)
		return
	}
	file, err := os.Open(filepath.Join(a.data, rev.ArtifactKey, name))
	if err != nil {
		http.NotFound(w, r)
		return
	}
	defer file.Close()
	info, err := file.Stat()
	if err != nil || !info.Mode().IsRegular() {
		http.NotFound(w, r)
		return
	}
	w.Header().Set("Content-Type", kind)
	w.Header().Set("Cache-Control", "private, max-age=86400, immutable")
	if name == "build.py" || name == "model.blend" || name == "build.log" {
		w.Header().Set("Content-Disposition", fmt.Sprintf("attachment; filename=%q", name))
	}
	http.ServeContent(w, r, name, info.ModTime(), file)
}

// draftInfo describes a build that is still running. It is read straight out of
// data/work/<slug>/ — the scratch area the generator owns — so the workbench can
// show the newest renders while a model is being made, instead of staying blank
// until the commit at the very end.
//
// A draft is deliberately *not* a version: no revision record is written, it
// never shows up in the history list, and deleting the work dir is always safe.
type draftInfo struct {
	Slug      string               `json:"slug"`
	Exists    bool                 `json:"exists"`
	UpdatedAt string               `json:"updatedAt,omitempty"`
	Pending   int                  `json:"pending,omitempty"`
	Stage     string               `json:"stage,omitempty"`
	Note      string               `json:"note,omitempty"`
	Files     map[string]draftFile `json:"files,omitempty"`
}

type draftFile struct {
	Size  int64  `json:"size"`
	MTime int64  `json:"mtime"`
	URL   string `json:"url"`
}

func (a *app) draftDir(slug string) string { return filepath.Join(a.data, "work", slug) }

func (a *app) getDraft(w http.ResponseWriter, r *http.Request) {
	slug := r.PathValue("slug")
	if !slugRE.MatchString(slug) {
		http.NotFound(w, r)
		return
	}
	dir := a.draftDir(slug)
	info := draftInfo{Slug: slug, Files: map[string]draftFile{}}
	var newest time.Time
	for name := range files {
		st, err := os.Stat(filepath.Join(dir, name))
		if err != nil || !st.Mode().IsRegular() {
			continue
		}
		info.Files[name] = draftFile{
			Size:  st.Size(),
			MTime: st.ModTime().Unix(),
			// mtime in the query keeps the browser from ever reusing a stale
			// render while the generator rewrites the same path every few seconds
			URL: fmt.Sprintf("/draft/%s/%s?v=%d", slug, name, st.ModTime().UnixNano()),
		}
		if st.ModTime().After(newest) {
			newest = st.ModTime()
		}
	}
	// progress.json is the generator's own narration ("烘焙 3/12"); optional,
	// because a draft is still useful without it.
	var progress struct {
		Stage     string `json:"stage"`
		Note      string `json:"note"`
		UpdatedAt string `json:"updatedAt"`
	}
	if raw, err := os.ReadFile(filepath.Join(dir, "progress.json")); err == nil {
		if json.Unmarshal(raw, &progress) == nil {
			info.Stage, info.Note = progress.Stage, progress.Note
		}
	}
	info.Exists = len(info.Files) > 0
	if !newest.IsZero() {
		info.UpdatedAt = newest.UTC().Format(time.RFC3339)
	}
	if revs, err := a.store.listRevisions(slug); err == nil {
		for _, rev := range revs {
			if rev.Status == "pending" {
				info.Pending = rev.Version
			}
		}
	}
	reply(w, 200, info)
}

func (a *app) serveDraft(w http.ResponseWriter, r *http.Request) {
	slug, name := r.PathValue("slug"), r.PathValue("name")
	kind, ok := files[name]
	if !ok || !slugRE.MatchString(slug) {
		http.NotFound(w, r)
		return
	}
	file, err := os.Open(filepath.Join(a.draftDir(slug), name))
	if err != nil {
		http.NotFound(w, r)
		return
	}
	defer file.Close()
	info, err := file.Stat()
	if err != nil || !info.Mode().IsRegular() {
		http.NotFound(w, r)
		return
	}
	w.Header().Set("Content-Type", kind)
	// the draft path is rewritten in place every few seconds: name in the query is
	// the cache key, the response itself must never be cached
	w.Header().Set("Cache-Control", "no-store")
	if name == "build.py" || name == "model.blend" || name == "build.log" {
		w.Header().Set("Content-Disposition", fmt.Sprintf("attachment; filename=%q", name))
	}
	http.ServeContent(w, r, name, info.ModTime(), file)
}

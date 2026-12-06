package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"sync"
	"syscall"
	"time"
)

// The workbench keeps its metadata in plain JSON files next to the artifacts:
//
//	data/<artifactKey>/model.glb …      immutable files, one directory per upload
//	data/projects/<slug>/project.json    project metadata
//	data/projects/<slug>/revisions/00001.json
//
// MongoDB used to provide the uniqueness index and the atomic pending→ready
// transition. On the filesystem that is one writer process (an exclusive lock on
// data/.lock), version numbers handed out under a mutex, and temp-file+rename so
// a reader always sees a complete record.

var (
	errNotFound  = errors.New("not found")
	errConflict  = errors.New("conflict")
	errDuplicate = errors.New("duplicate")
)

// fault carries a user-facing message; its kind decides the HTTP status.
type fault struct {
	kind error
	msg  string
}

func (e *fault) Error() string { return e.msg }
func (e *fault) Unwrap() error { return e.kind }

func notFound(format string, args ...any) error {
	return &fault{kind: errNotFound, msg: fmt.Sprintf(format, args...)}
}
func conflict(format string, args ...any) error {
	return &fault{kind: errConflict, msg: fmt.Sprintf(format, args...)}
}
func duplicate(format string, args ...any) error {
	return &fault{kind: errDuplicate, msg: fmt.Sprintf(format, args...)}
}

type Project struct {
	ID              string    `json:"id"`
	Slug            string    `json:"slug"`
	Name            string    `json:"name"`
	Description     string    `json:"description"`
	CurrentRevision int       `json:"currentRevision,omitempty"`
	RevisionCount   int       `json:"revisionCount,omitempty"`
	PreviewPath     string    `json:"previewPath,omitempty"`
	CreatedAt       time.Time `json:"createdAt"`
	UpdatedAt       time.Time `json:"updatedAt"`
}

type Revision struct {
	ID            string            `json:"id"`
	ProjectID     string            `json:"projectId"`
	Version       int               `json:"version"`
	ParentVersion int               `json:"parentVersion"`
	Status        string            `json:"status"`
	Instruction   string            `json:"instruction"`
	Summary       string            `json:"summary"`
	ArtifactKey   string            `json:"-"`
	Files         []string          `json:"-"`
	GLBPath       string            `json:"glbPath,omitempty"`
	BlendPath     string            `json:"blendPath,omitempty"`
	LogPath       string            `json:"logPath,omitempty"`
	ScriptPath    string            `json:"scriptPath,omitempty"`
	PreviewPaths  map[string]string `json:"previewPaths,omitempty"`
	FileSize      int64             `json:"fileSize,omitempty"`
	DiskPath      string            `json:"diskPath,omitempty"`
	Error         string            `json:"error,omitempty"`
	CreatedAt     time.Time         `json:"createdAt"`
	UpdatedAt     time.Time         `json:"updatedAt"`
}

type CreateProjectRequest struct{ Name, Slug, Description string }
type CreateRevisionRequest struct {
	Instruction string `json:"instruction"`
	BaseVersion int    `json:"baseVersion"`
}

// DeleteReport is what a delete (or a dry run of it) actually removed.
type DeleteReport struct {
	DryRun    bool     `json:"dryRun,omitempty"`
	Slug      string   `json:"slug"`
	Versions  int      `json:"versions"`
	Artifacts int      `json:"artifacts"`
	Bytes     int64    `json:"bytes"`
	Dirs      []string `json:"dirs,omitempty"`
}

// publishInput is the payload submitArtifacts ends a pending revision with.
type publishInput struct {
	Summary     string
	ArtifactKey string
	Files       []string
	FileSize    int64
}

type projectRecord struct {
	Slug        string    `json:"slug"`
	Name        string    `json:"name"`
	Description string    `json:"description"`
	CreatedAt   time.Time `json:"createdAt"`
	UpdatedAt   time.Time `json:"updatedAt"`
}

type revisionRecord struct {
	Version       int       `json:"version"`
	ParentVersion int       `json:"parentVersion"`
	Status        string    `json:"status"`
	Instruction   string    `json:"instruction"`
	Summary       string    `json:"summary"`
	ArtifactKey   string    `json:"artifactKey,omitempty"`
	Files         []string  `json:"files,omitempty"`
	FileSize      int64     `json:"fileSize,omitempty"`
	Error         string    `json:"error,omitempty"`
	CreatedAt     time.Time `json:"createdAt"`
	UpdatedAt     time.Time `json:"updatedAt"`
}

var (
	revisionFileRE = regexp.MustCompile(`^(\d{5})\.json$`)
	previewNames   = map[string]string{
		"front.png": "front", "side.png": "side",
		"three-quarter.png": "three_quarter", "back.png": "back",
	}
)

type store struct {
	data string     // data dir as configured
	abs  string     // same dir, absolute: what the UI shows as file paths
	mu   sync.Mutex // serialises every metadata write
	lock *os.File   // exclusive whole-store lock, stops a second instance
}

func openStore(data string) (*store, error) {
	if err := os.MkdirAll(filepath.Join(data, "projects"), 0o700); err != nil {
		return nil, err
	}
	lock, err := os.OpenFile(filepath.Join(data, ".lock"), os.O_CREATE|os.O_RDWR, 0o600)
	if err != nil {
		return nil, err
	}
	if err := syscall.Flock(int(lock.Fd()), syscall.LOCK_EX|syscall.LOCK_NB); err != nil {
		_ = lock.Close()
		return nil, fmt.Errorf("另一个工作台实例正在使用 %s", data)
	}
	abs, err := filepath.Abs(data)
	if err != nil {
		_ = lock.Close()
		return nil, err
	}
	return &store{data: data, abs: abs, lock: lock}, nil
}

func (s *store) close() error {
	if s.lock == nil {
		return nil
	}
	err := syscall.Flock(int(s.lock.Fd()), syscall.LOCK_UN)
	return errors.Join(err, s.lock.Close())
}

// ── paths ──────────────────────────────────────────────────────────────────

func (s *store) projectsDir() string { return filepath.Join(s.data, "projects") }
func (s *store) projectDir(slug string) string {
	return filepath.Join(s.projectsDir(), slug)
}
func (s *store) revisionsDir(slug string) string {
	return filepath.Join(s.projectDir(slug), "revisions")
}
func (s *store) revisionPath(slug string, version int) string {
	return filepath.Join(s.revisionsDir(slug), fmt.Sprintf("%05d.json", version))
}
func (s *store) artifactDir(key string) string { return filepath.Join(s.data, key) }

// ── json io ────────────────────────────────────────────────────────────────

func writeJSON(path string, v any) error {
	data, err := json.MarshalIndent(v, "", "  ")
	if err != nil {
		return err
	}
	data = append(data, '\n')
	file, err := os.CreateTemp(filepath.Dir(path), filepath.Base(path)+".*")
	if err != nil {
		return err
	}
	tmp := file.Name()
	defer os.Remove(tmp)
	if _, err := file.Write(data); err != nil {
		_ = file.Close()
		return err
	}
	if err := file.Sync(); err != nil {
		_ = file.Close()
		return err
	}
	if err := file.Close(); err != nil {
		return err
	}
	return os.Rename(tmp, path)
}

func readJSONFile(path string, v any) error {
	data, err := os.ReadFile(path)
	if errors.Is(err, os.ErrNotExist) {
		return errNotFound
	}
	if err != nil {
		return err
	}
	return json.Unmarshal(data, v)
}

// ── conversions ────────────────────────────────────────────────────────────

func (r projectRecord) project() Project {
	return Project{ID: r.Slug, Slug: r.Slug, Name: r.Name, Description: r.Description,
		CreatedAt: r.CreatedAt, UpdatedAt: r.UpdatedAt}
}

// revisionView converts a stored record into the API shape. Links and disk
// paths are derived from the artifact key, so a copied version reads correctly
// without storing anything twice.
func (s *store) revisionView(slug string, r revisionRecord) Revision {
	rev := Revision{
		ID:            fmt.Sprintf("%s@%d", slug, r.Version),
		ProjectID:     slug,
		Version:       r.Version,
		ParentVersion: r.ParentVersion,
		Status:        r.Status,
		Instruction:   r.Instruction,
		Summary:       r.Summary,
		ArtifactKey:   r.ArtifactKey,
		Files:         r.Files,
		FileSize:      r.FileSize,
		Error:         r.Error,
		CreatedAt:     r.CreatedAt,
		UpdatedAt:     r.UpdatedAt,
	}
	if r.Status != "ready" {
		return rev
	}
	// URLs are derived, never stored: a version's links cannot go stale.
	base := fmt.Sprintf("/models/%s/%d/", slug, r.Version)
	for _, name := range r.Files {
		switch name {
		case "model.glb":
			rev.GLBPath = base + name
		case "model.blend":
			rev.BlendPath = base + name
		case "build.py":
			rev.ScriptPath = base + name
		case "build.log":
			rev.LogPath = base + name
		default:
			if angle, ok := previewNames[name]; ok {
				if rev.PreviewPaths == nil {
					rev.PreviewPaths = map[string]string{}
				}
				rev.PreviewPaths[angle] = base + name
			}
		}
	}
	// The same GLB can serve several versions (restore copies the artifact
	// dir), so the on-disk path is always derived from the key, never stored.
	if keyRE.MatchString(r.ArtifactKey) {
		for _, name := range r.Files {
			if name == "model.glb" {
				rev.DiskPath = filepath.Join(s.abs, r.ArtifactKey, name)
			}
		}
	}
	return rev
}

// previewOf picks the image the project rail shows for a version.
func previewOf(rev Revision) string {
	for _, angle := range []string{"three_quarter", "front", "side", "back"} {
		if path := rev.PreviewPaths[angle]; path != "" {
			return path
		}
	}
	return ""
}

// decorate fills the list-only fields of a project: newest ready version, how
// many versions exist, and a thumbnail from the newest version that has one.
func (s *store) decorate(p Project, revs []Revision) Project {
	p.RevisionCount = len(revs)
	for _, rev := range revs { // newest first
		if rev.UpdatedAt.After(p.UpdatedAt) {
			p.UpdatedAt = rev.UpdatedAt
		}
		if rev.Status != "ready" {
			continue
		}
		if rev.Version > p.CurrentRevision {
			p.CurrentRevision = rev.Version
		}
		if p.PreviewPath == "" {
			p.PreviewPath = previewOf(rev)
		}
	}
	return p
}

// ── projects ───────────────────────────────────────────────────────────────

func (s *store) createProject(req CreateProjectRequest) (Project, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	dir := s.projectDir(req.Slug)
	if err := os.Mkdir(dir, 0o700); err != nil {
		if errors.Is(err, os.ErrExist) {
			return Project{}, duplicate("项目 slug 已被占用：%s", req.Slug)
		}
		return Project{}, err
	}
	now := time.Now().UTC()
	rec := projectRecord{Slug: req.Slug, Name: req.Name, Description: req.Description, CreatedAt: now, UpdatedAt: now}
	err := os.Mkdir(s.revisionsDir(req.Slug), 0o700)
	if err == nil {
		err = writeJSON(filepath.Join(dir, "project.json"), rec)
	}
	if err != nil {
		_ = os.RemoveAll(dir)
		return Project{}, err
	}
	return rec.project(), nil
}

func (s *store) listProjects() ([]Project, error) {
	entries, err := os.ReadDir(s.projectsDir())
	if errors.Is(err, os.ErrNotExist) {
		return []Project{}, nil
	}
	if err != nil {
		return nil, err
	}
	out := []Project{}
	for _, entry := range entries {
		slug := entry.Name()
		if !entry.IsDir() || !slugRE.MatchString(slug) {
			continue
		}
		p, revs, err := s.loadProject(slug)
		if err != nil {
			continue // a half-written or foreign directory must not break the list
		}
		p = s.decorate(p, revs)
		out = append(out, p)
	}
	sort.Slice(out, func(i, j int) bool {
		if out[i].UpdatedAt.Equal(out[j].UpdatedAt) {
			return out[i].Slug < out[j].Slug
		}
		return out[i].UpdatedAt.After(out[j].UpdatedAt)
	})
	return out, nil
}

func (s *store) project(slug string) (Project, error) {
	p, _, err := s.loadProject(slug)
	if err != nil {
		if errors.Is(err, errNotFound) {
			return Project{}, notFound("没有这个项目：%s", slug)
		}
		return Project{}, err
	}
	return p, nil
}

func (s *store) loadProject(slug string) (Project, []Revision, error) {
	if !slugRE.MatchString(slug) {
		return Project{}, nil, errNotFound
	}
	var rec projectRecord
	if err := readJSONFile(filepath.Join(s.projectDir(slug), "project.json"), &rec); err != nil {
		if errors.Is(err, errNotFound) {
			return Project{}, nil, errNotFound
		}
		return Project{}, nil, err
	}
	revs, err := s.listRevisions(slug)
	if err != nil {
		return Project{}, nil, err
	}
	return rec.project(), revs, nil
}

// current fills the derived fields (newest ready version, thumbnail) for a
// single project.
func (s *store) current(p Project) (Project, error) {
	revs, err := s.listRevisions(p.Slug)
	if err != nil {
		return p, err
	}
	return s.decorate(p, revs), nil
}

// ── revisions ──────────────────────────────────────────────────────────────

func (s *store) listRevisions(slug string) ([]Revision, error) {
	entries, err := os.ReadDir(s.revisionsDir(slug))
	if errors.Is(err, os.ErrNotExist) {
		return []Revision{}, nil
	}
	if err != nil {
		return nil, err
	}
	out := []Revision{}
	for _, entry := range entries {
		if entry.IsDir() || !revisionFileRE.MatchString(entry.Name()) {
			continue
		}
		var rec revisionRecord
		if err := readJSONFile(filepath.Join(s.revisionsDir(slug), entry.Name()), &rec); err != nil {
			return nil, fmt.Errorf("读取 %s/%s 失败：%w", slug, entry.Name(), err)
		}
		out = append(out, s.revisionView(slug, rec))
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Version > out[j].Version })
	return out, nil
}

func (s *store) revision(slug string, version int) (Revision, error) {
	var rec revisionRecord
	if err := readJSONFile(s.revisionPath(slug, version), &rec); err != nil {
		if errors.Is(err, errNotFound) {
			return Revision{}, notFound("项目 %s 没有 v%d", slug, version)
		}
		return Revision{}, err
	}
	return s.revisionView(slug, rec), nil
}

func (s *store) nextVersion(slug string) int {
	entries, err := os.ReadDir(s.revisionsDir(slug))
	if err != nil {
		return 1
	}
	max := 0
	for _, entry := range entries {
		if m := revisionFileRE.FindStringSubmatch(entry.Name()); m != nil {
			if n, err := strconv.Atoi(m[1]); err == nil && n > max {
				max = n
			}
		}
	}
	return max + 1
}

// createRevision allocates the next version and writes the pending record.
func (s *store) createRevision(slug string, parent int, instruction string) (Revision, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if _, err := s.project(slug); err != nil {
		return Revision{}, err
	}
	now := time.Now().UTC()
	rec := revisionRecord{
		Version: s.nextVersion(slug), ParentVersion: parent, Status: "pending",
		Instruction: instruction, CreatedAt: now, UpdatedAt: now,
	}
	return s.revisionView(slug, rec), writeJSON(s.revisionPath(slug, rec.Version), rec)
}

// insertCopy writes an extra record that reuses another version's artifact
// directory (restore); the source record is never modified.
func (s *store) insertCopy(slug string, source Revision, instruction string) (Revision, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if _, err := s.project(slug); err != nil {
		return Revision{}, err
	}
	now := time.Now().UTC()
	rec := revisionRecord{
		Version: s.nextVersion(slug), ParentVersion: source.Version, Status: "ready",
		Instruction: instruction, Summary: instruction,
		ArtifactKey: source.ArtifactKey, Files: source.Files, FileSize: source.FileSize,
		CreatedAt: now, UpdatedAt: now,
	}
	return s.revisionView(slug, rec), writeJSON(s.revisionPath(slug, rec.Version), rec)
}

// publish ends a pending revision with the uploaded artifacts.
func (s *store) publish(slug string, version int, in publishInput) (Revision, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	rec, err := s.readRecord(slug, version)
	if err != nil {
		return Revision{}, err
	}
	if rec.Status != "pending" {
		return Revision{}, conflict("该版本已结束，不可覆盖")
	}
	rec.Status = "ready"
	rec.Summary = in.Summary
	rec.ArtifactKey = in.ArtifactKey
	rec.Files = in.Files
	rec.FileSize = in.FileSize
	rec.Error = ""
	rec.UpdatedAt = time.Now().UTC()
	return s.revisionView(slug, rec), writeJSON(s.revisionPath(slug, version), rec)
}

func (s *store) fail(slug string, version int, reason string) (Revision, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	rec, err := s.readRecord(slug, version)
	if err != nil {
		return Revision{}, err
	}
	if rec.Status != "pending" {
		return Revision{}, conflict("该版本已结束，不可覆盖")
	}
	rec.Status = "failed"
	rec.Error = reason
	rec.UpdatedAt = time.Now().UTC()
	return s.revisionView(slug, rec), writeJSON(s.revisionPath(slug, version), rec)
}

func (s *store) readRecord(slug string, version int) (revisionRecord, error) {
	var rec revisionRecord
	if err := readJSONFile(s.revisionPath(slug, version), &rec); err != nil {
		if errors.Is(err, errNotFound) {
			return rec, notFound("项目 %s 没有 v%d", slug, version)
		}
		return rec, err
	}
	return rec, nil
}

// ── deletion ───────────────────────────────────────────────────────────────

// deleteRevision drops one record. Artifact directories are reference counted,
// so a directory shared by several versions (restore) survives until its last
// reference is gone.
func (s *store) deleteRevision(slug string, version int, dryRun bool) (DeleteReport, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	rec, err := s.readRecord(slug, version)
	if err != nil {
		return DeleteReport{}, err
	}
	if rec.Status == "pending" {
		return DeleteReport{}, conflict("v%d 还在生成中，不能删除", version)
	}
	report := DeleteReport{DryRun: dryRun, Slug: slug, Versions: 1}
	if dryRun {
		if rec.ArtifactKey != "" && s.referenceCount(rec.ArtifactKey) <= 1 {
			report.Artifacts, report.Bytes = 1, dirSize(s.artifactDir(rec.ArtifactKey))
			report.Dirs = []string{rec.ArtifactKey}
		}
		return report, nil
	}
	if err := os.Remove(s.revisionPath(slug, version)); err != nil && !errors.Is(err, os.ErrNotExist) {
		return DeleteReport{}, err
	}
	dirs, bytes, err := s.collectGarbageLocked()
	if err != nil {
		return DeleteReport{}, err
	}
	report.Artifacts, report.Bytes, report.Dirs = len(dirs), bytes, dirs
	return report, nil
}

func (s *store) deleteProject(slug string, dryRun bool) (DeleteReport, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	p, revs, err := s.loadProject(slug)
	if err != nil {
		if errors.Is(err, errNotFound) {
			return DeleteReport{}, notFound("没有这个项目：%s", slug)
		}
		return DeleteReport{}, err
	}
	for _, rev := range revs {
		if rev.Status == "pending" {
			return DeleteReport{}, conflict("项目还有一个生成中的版本 v%d，等它结束再删", rev.Version)
		}
	}
	report := DeleteReport{DryRun: dryRun, Slug: p.Slug, Versions: len(revs)}
	if dryRun {
		keys := map[string]bool{}
		for _, rev := range revs {
			if rev.ArtifactKey != "" {
				keys[rev.ArtifactKey] = true
			}
		}
		for key := range keys {
			if s.referenceCount(key) <= 1 {
				report.Artifacts++
				report.Bytes += dirSize(s.artifactDir(key))
				report.Dirs = append(report.Dirs, key)
			}
		}
		sort.Strings(report.Dirs)
		return report, nil
	}
	if err := os.RemoveAll(s.projectDir(slug)); err != nil {
		return DeleteReport{}, err
	}
	dirs, bytes, err := s.collectGarbageLocked()
	if err != nil {
		return DeleteReport{}, err
	}
	report.Artifacts, report.Bytes, report.Dirs = len(dirs), bytes, dirs
	return report, nil
}

// referenceCount counts revision records pointing at an artifact directory.
func (s *store) referenceCount(key string) int {
	count := 0
	entries, err := os.ReadDir(s.projectsDir())
	if err != nil {
		return count
	}
	for _, entry := range entries {
		if !entry.IsDir() || !slugRE.MatchString(entry.Name()) {
			continue
		}
		revs, err := s.listRevisions(entry.Name())
		if err != nil {
			continue
		}
		for _, rev := range revs {
			if rev.ArtifactKey == key {
				count++
			}
		}
	}
	return count
}

// collectGarbageLocked removes artifact directories no revision refers to. Only
// names that look like an artifact key are touched; anything else in the data
// directory is left alone.
func (s *store) collectGarbageLocked() ([]string, int64, error) {
	used := map[string]bool{}
	entries, err := os.ReadDir(s.projectsDir())
	if err != nil {
		return nil, 0, err
	}
	for _, entry := range entries {
		if !entry.IsDir() || !slugRE.MatchString(entry.Name()) {
			continue
		}
		revs, err := s.listRevisions(entry.Name())
		if err != nil {
			return nil, 0, err
		}
		for _, rev := range revs {
			if rev.ArtifactKey != "" {
				used[rev.ArtifactKey] = true
			}
		}
	}
	data, err := os.ReadDir(s.data)
	if err != nil {
		return nil, 0, err
	}
	var dirs []string
	var bytes int64
	for _, entry := range data {
		name := entry.Name()
		if !entry.IsDir() || !keyRE.MatchString(name) || used[name] {
			continue
		}
		size := dirSize(s.artifactDir(name))
		if err := os.RemoveAll(s.artifactDir(name)); err != nil {
			return dirs, bytes, err
		}
		dirs = append(dirs, name)
		bytes += size
	}
	return dirs, bytes, nil
}

// gc is run at startup so an interrupted delete cannot leave blobs behind.
func (s *store) gc() ([]string, int64, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.collectGarbageLocked()
}

func dirSize(dir string) int64 {
	var total int64
	_ = filepath.Walk(dir, func(_ string, info os.FileInfo, err error) error {
		if err == nil && info.Mode().IsRegular() {
			total += info.Size()
		}
		return nil
	})
	return total
}

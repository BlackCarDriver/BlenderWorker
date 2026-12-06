package main

import (
	"bytes"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"image"
	"image/png"
	"io"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func glbFixture(extra string) []byte {
	doc := `{"asset":{"version":"2.0"},"scenes":[{}],"meshes":[{}]` + extra + `}`
	doc += strings.Repeat(" ", (4-len(doc)%4)%4)
	out := make([]byte, 20, 20+len(doc))
	copy(out, "glTF")
	binary.LittleEndian.PutUint32(out[4:], 2)
	binary.LittleEndian.PutUint32(out[8:], uint32(20+len(doc)))
	binary.LittleEndian.PutUint32(out[12:], uint32(len(doc)))
	copy(out[16:], "JSON")
	return append(out, doc...)
}

func pngFixture(t *testing.T) []byte {
	t.Helper()
	var buf bytes.Buffer
	if err := png.Encode(&buf, image.NewRGBA(image.Rect(0, 0, 4, 4))); err != nil {
		t.Fatal(err)
	}
	return buf.Bytes()
}

func TestValidateGLB(t *testing.T) {
	good := glbFixture("")
	for _, tc := range []struct {
		name  string
		raw   []byte
		valid bool
	}{
		{"basic container", good, true},
		{"incomplete", good[:len(good)-1], false},
		{"external image", glbFixture(`,"images":[{"uri":"https://example.com/a.png"}]`), false},
		{"missing bin", glbFixture(`,"buffers":[{"byteLength":4}]`), false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			file := filepath.Join(t.TempDir(), "model.glb")
			if err := os.WriteFile(file, tc.raw, 0600); err != nil {
				t.Fatal(err)
			}
			if err := validateGLB(file, int64(len(tc.raw))); (err == nil) != tc.valid {
				t.Fatalf("validation: %v", err)
			}
		})
	}
}

func TestStaticAndLocalBoundary(t *testing.T) {
	h := (&app{eventsHub: newEventHub()}).routes()
	for _, tc := range []struct {
		method, path, host, origin string
		status                     int
	}{
		{"GET", "/", "127.0.0.1:8097", "", 200},
		{"GET", "/model-viewer-4.0.0.min.js", "127.0.0.1:8097", "", 200},
		{"GET", "/", "example.com", "", 403},
		{"POST", "/api/projects", "localhost:8097", "http://localhost:8097", 403},
		{"POST", "/api/projects/example/revisions/1/restore", "localhost:8097", "https://example.com", 403},
		{"DELETE", "/api/projects/example", "localhost:8097", "https://example.com", 403},
	} {
		w := httptest.NewRecorder()
		r := httptest.NewRequest(tc.method, tc.path, nil)
		r.Host = tc.host
		if tc.origin != "" {
			r.Header.Set("Origin", tc.origin)
		}
		h.ServeHTTP(w, r)
		if w.Code != tc.status {
			t.Errorf("%s %s: got %d want %d", tc.method, tc.path, w.Code, tc.status)
		}
	}
}

func TestSingleWriter(t *testing.T) {
	data := t.TempDir()
	first, err := openStore(data)
	if err != nil {
		t.Fatal(err)
	}
	defer first.close()
	if second, err := openStore(data); err == nil {
		second.close()
		t.Fatal("a second instance must not share the data directory")
	}
	first.close()
	third, err := openStore(data)
	if err != nil {
		t.Fatalf("the lock must be released on close: %v", err)
	}
	third.close()
}

func TestFileWorkflow(t *testing.T) {
	data := t.TempDir()
	s, err := openStore(data)
	if err != nil {
		t.Fatal(err)
	}
	defer s.close()
	a := &app{store: s, data: data, eventsHub: newEventHub()}
	h := a.routes()
	call := func(method, path string, body io.Reader, kind string, status int) []byte {
		t.Helper()
		r := httptest.NewRequest(method, "http://localhost"+path, body)
		if kind != "" {
			r.Header.Set("Content-Type", kind)
		}
		w := httptest.NewRecorder()
		h.ServeHTTP(w, r)
		if w.Code != status {
			t.Fatalf("%s %s: got %d want %d: %s", method, path, w.Code, status, w.Body.String())
		}
		return w.Body.Bytes()
	}
	post := func(path, body string, status int) []byte {
		return call(http.MethodPost, path, strings.NewReader(body), "application/json", status)
	}
	var p Project
	var rev Revision
	const base = "/api/projects/example"
	const revs = base + "/revisions"
	decode := func(raw []byte, dst any) {
		t.Helper()
		if err := json.Unmarshal(raw, dst); err != nil {
			t.Fatal(err)
		}
	}
	post("/api/projects", `{"name":"Example","slug":"example"}`, 201)
	post("/api/projects", `{"name":"Again","slug":"example"}`, 409)
	ch, unsubscribe := a.eventsHub.subscribe()
	defer unsubscribe()
	post(revs, `{"instruction":"Make first version"}`, 201)
	upload := func(n int, raw []byte, withSource bool, status int) []byte {
		t.Helper()
		var body bytes.Buffer
		form := multipart.NewWriter(&body)
		write := func(name, filename string, data []byte) {
			out, err := form.CreateFormFile(name, filename)
			if err != nil {
				t.Fatal(err)
			}
			if _, err := out.Write(data); err != nil {
				t.Fatal(err)
			}
		}
		write("glb", "test.glb", raw)
		if withSource {
			write("script", "build.py", []byte("# source"))
			write("preview_three_quarter", "three-quarter.png", pngFixture(t))
		}
		if err := form.Close(); err != nil {
			t.Fatal(err)
		}
		return call("POST", fmt.Sprintf("%s/%d/artifacts", revs, n), &body, form.FormDataContentType(), status)
	}
	original := glbFixture("")
	upload(1, original, false, 400)
	upload(1, []byte("bad"), true, 400)
	upload(1, original, true, 200)
	upload(1, original, true, 409)
	// The rail needs a thumbnail and a version count; the info panel shows the
	// GLB path on disk, which must be absolute and real.
	var list []Project
	decode(call("GET", "/api/projects", nil, "", 200), &list)
	if len(list) != 1 || list[0].PreviewPath != "/models/example/1/three-quarter.png" || list[0].RevisionCount != 1 {
		t.Fatalf("project thumbnail metadata missing: %+v", list)
	}
	decode(call("GET", revs+"/1", nil, "", 200), &rev)
	if !strings.HasSuffix(rev.DiskPath, "model.glb") || !filepath.IsAbs(rev.DiskPath) {
		t.Fatalf("revision disk path missing: %+v", rev)
	}
	if _, err := os.Stat(rev.DiskPath); err != nil {
		t.Fatalf("disk path does not exist: %v", err)
	}
	decode(call("GET", revs, nil, "", 200), &[]Revision{})
	decode(post(revs, `{"instruction":"Try a change"}`, 201), &rev)
	if rev.Version != 2 || rev.ParentVersion != 1 {
		t.Fatalf("unexpected version: %+v", rev)
	}
	post(revs+"/2/fail", `{"error":"generation failed"}`, 200)
	decode(call("GET", base, nil, "", 200), &p)
	if p.CurrentRevision != 1 {
		t.Fatalf("failure changed current version: %+v", p)
	}
	// a pending version cannot be deleted, an ended one can
	post(revs, `{"instruction":"Try again"}`, 201)
	call("DELETE", revs+"/3", nil, "", 409)
	upload(3, glbFixture(`,"extras":{"variant":true}`), true, 200)
	decode(post(revs+"/1/restore", "", 201), &rev)
	if rev.Version != 4 || rev.ParentVersion != 1 || rev.ScriptPath != "/models/example/4/build.py" {
		t.Fatalf("unexpected restored version: %+v", rev)
	}
	if raw := call("GET", rev.GLBPath, nil, "", 200); !bytes.Equal(raw, original) {
		t.Fatal("restored GLB changed")
	}
	if rev.PreviewPaths["three_quarter"] != "/models/example/4/three-quarter.png" {
		t.Fatalf("restored previews lost: %+v", rev.PreviewPaths)
	}
	decode(call("GET", base, nil, "", 200), &p)
	if p.CurrentRevision != 4 {
		t.Fatalf("restore did not change current version: %+v", p)
	}
	select {
	case event := <-ch:
		if !strings.Contains(string(event), "revision_created") {
			t.Errorf("unexpected event: %s", event)
		}
	default:
		t.Error("expected revision event")
	}

	// Metadata must be readable as plain files, not through the API.
	if _, err := os.Stat(filepath.Join(data, "projects", "example", "revisions", "00001.json")); err != nil {
		t.Fatalf("revision record missing: %v", err)
	}

	// v4 shares v1's artifact directory: deleting it must not remove the blobs.
	var report DeleteReport
	decode(call("DELETE", revs+"/4", nil, "", 200), &report)
	if report.Versions != 1 || report.Artifacts != 0 {
		t.Fatalf("shared artifacts were touched: %+v", report)
	}
	decode(call("GET", revs+"/1", nil, "", 200), &rev)
	if rev.Status != "ready" || rev.GLBPath == "" {
		t.Fatalf("deleting a copy broke the source version: %+v", rev)
	}
	// Deleting the last reference collects the directory.
	decode(call("DELETE", revs+"/1", nil, "", 200), &report)
	if report.Artifacts != 1 || report.Bytes == 0 {
		t.Fatalf("orphan artifacts were kept: %+v", report)
	}
	// Deleting the current version falls back to the previous ready one.
	decode(call("GET", base, nil, "", 200), &p)
	if p.CurrentRevision != 3 {
		t.Fatalf("current version did not fall back: %+v", p)
	}
	// Project deletion needs the slug repeated, and a dry run removes nothing.
	call("DELETE", base+"?confirm=nope", nil, "", 400)
	decode(call("DELETE", base+"?confirm=example&dry=1", nil, "", 200), &report)
	if !report.DryRun || report.Versions != 2 || report.Artifacts != 1 {
		t.Fatalf("unexpected dry run: %+v", report)
	}
	if _, err := os.Stat(filepath.Join(data, "projects", "example")); err != nil {
		t.Fatal("dry run removed the project")
	}
	decode(call("DELETE", base+"?confirm=example", nil, "", 200), &report)
	if report.Versions != 2 || report.Artifacts != 1 {
		t.Fatalf("unexpected project delete: %+v", report)
	}
	decode(call("GET", "/api/projects", nil, "", 200), &[]Project{})
	if left, _ := os.ReadDir(data); len(left) != 2 { // projects/ and .lock
		names := []string{}
		for _, entry := range left {
			names = append(names, entry.Name())
		}
		t.Fatalf("artifact directories left behind: %v", names)
	}
	// A project with a pending revision refuses deletion.
	post("/api/projects", `{"name":"Pending","slug":"pending"}`, 201)
	post("/api/projects/pending/revisions", `{"instruction":"in flight"}`, 201)
	call("DELETE", "/api/projects/pending?confirm=pending", nil, "", 409)
}

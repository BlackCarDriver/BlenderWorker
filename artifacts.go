package main

import (
	"crypto/rand"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"image/png"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"sort"
	"strings"
)

const maxUpload = 128 << 20

var uploadFields = map[string]string{
	"glb": "model.glb", "blend": "model.blend", "script": "build.py", "log": "build.log",
	"preview_front": "front.png", "preview_side": "side.png", "preview_three_quarter": "three-quarter.png", "preview_back": "back.png",
}

func (a *app) submitArtifacts(w http.ResponseWriter, r *http.Request) {
	rev, ok := a.get(w, r)
	if !ok {
		return
	}
	if rev.Status != "pending" {
		problem(w, 409, "该版本已结束，不可覆盖")
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, maxUpload)
	if err := r.ParseMultipartForm(2 << 20); err != nil {
		var tooBig *http.MaxBytesError
		if errors.As(err, &tooBig) {
			problem(w, 413, "全部产物合计不能超过 128 MiB")
			return
		}
		problem(w, 400, "无效 multipart 表单")
		return
	}
	defer r.MultipartForm.RemoveAll()
	for f, headers := range r.MultipartForm.File {
		if uploadFields[f] == "" || len(headers) != 1 || headers[0].Size <= 0 {
			problem(w, 400, "未知、重复或为空的文件字段："+f)
			return
		}
	}
	if len(r.MultipartForm.File["glb"]) != 1 {
		problem(w, 400, "必须提交 glb 文件")
		return
	}
	if len(r.MultipartForm.File["script"]) == 0 && len(r.MultipartForm.File["blend"]) == 0 {
		problem(w, 400, "必须同时提交可编辑源文件：script 或 blend")
		return
	}
	summary := strings.TrimSpace(r.FormValue("summary"))
	if len(summary) > 8000 {
		problem(w, 400, "修改说明过长")
		return
	}
	if summary == "" {
		summary = "Pi 提交构建产物"
	}

	// Concurrent requests write into separate directories; publishing the
	// record is a single atomic rename, and serving requires status "ready".
	key := newArtifactKey()
	dir := filepath.Join(a.data, key)
	if err := os.Mkdir(dir, 0700); err != nil {
		problem(w, 500, "无法创建产物目录")
		return
	}
	keep := false
	defer func() {
		if !keep {
			_ = os.RemoveAll(dir)
		}
	}()
	files := make([]string, 0, len(r.MultipartForm.File))
	var size int64
	for field, headers := range r.MultipartForm.File {
		name := uploadFields[field]
		path := filepath.Join(dir, name)
		in, err := headers[0].Open()
		if err != nil {
			problem(w, 500, "无法读取上传文件")
			return
		}
		err = saveFile(path, in)
		_ = in.Close()
		if err != nil {
			problem(w, 500, "无法保存产物")
			return
		}
		switch field {
		case "glb":
			if err := validateGLB(path, headers[0].Size); err != nil {
				problem(w, 400, "GLB 无效："+err.Error())
				return
			}
			size = headers[0].Size
		case "blend", "script", "log":
		default:
			if !isPNG(path) {
				problem(w, 400, "预览图必须是 PNG："+field)
				return
			}
		}
		files = append(files, name)
	}
	sort.Strings(files)
	// A definitive failure leaves no trace; an ambiguous one only leaves an
	// unreferenced directory, which the startup sweep collects.
	updated, err := a.store.publish(rev.ProjectID, rev.Version, publishInput{
		Summary: summary, ArtifactKey: key, Files: files, FileSize: size,
	})
	if errors.Is(err, errConflict) || errors.Is(err, errNotFound) {
		problem(w, 409, "该版本已结束，不可覆盖")
		return
	}
	if err != nil {
		keep = true
		storeFailure(w, err)
		return
	}
	keep = true
	a.eventsHub.emit(r.PathValue("slug"), "revision_ready", rev.Version)
	reply(w, 200, updated)
}

// newArtifactKey returns the same 24-hex shape the old ObjectID keys had, so
// existing directories and keyRE keep working.
func newArtifactKey() string {
	var raw [12]byte
	if _, err := rand.Read(raw[:]); err != nil {
		panic(err)
	}
	return hex.EncodeToString(raw[:])
}

func saveFile(path string, in io.Reader) error {
	out, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil {
		return err
	}
	_, err = io.Copy(out, in)
	return errors.Join(err, out.Close())
}
func isPNG(path string) bool {
	f, err := os.Open(path)
	if err != nil {
		return false
	}
	defer f.Close()
	cfg, err := png.DecodeConfig(f)
	return err == nil && cfg.Width > 0 && cfg.Height > 0 && cfg.Width <= 8192 && cfg.Height <= 8192
}

// validateGLB does basic container checks; the renderer remains the visual check.
func validateGLB(path string, size int64) error {
	f, err := os.Open(path)
	if err != nil {
		return err
	}
	defer f.Close()
	var header [20]byte
	if _, err := io.ReadFull(f, header[:]); err != nil {
		return errors.New("文件头不完整")
	}
	u32 := binary.LittleEndian.Uint32
	if string(header[:4]) != "glTF" || u32(header[4:]) != 2 || int64(u32(header[8:])) != size {
		return errors.New("文件标识、版本或总长度不匹配")
	}
	n := int64(u32(header[12:]))
	if string(header[16:]) != "JSON" || n < 4 || n%4 != 0 || n > 16<<20 || n+20 > size {
		return errors.New("JSON 块无效或过大")
	}
	raw := make([]byte, int(n))
	if _, err := io.ReadFull(f, raw); err != nil {
		return errors.New("JSON 块不完整")
	}
	var doc struct {
		Asset          struct{ Version string }
		Scenes, Meshes []json.RawMessage
		Buffers        []struct {
			URI        string
			ByteLength int64
		}
		Images []struct{ URI string }
	}
	if err := json.Unmarshal(raw, &doc); err != nil || doc.Asset.Version != "2.0" || len(doc.Scenes) == 0 || len(doc.Meshes) == 0 {
		return errors.New("缺少 glTF 2.0 场景或网格")
	}
	hasBin := false
	for _, b := range doc.Buffers {
		if b.URI == "" {
			hasBin = true
			continue
		}
		if !strings.HasPrefix(b.URI, "data:") {
			return errors.New("缓冲区必须嵌入 GLB")
		}
	}
	for _, img := range doc.Images {
		if img.URI != "" && !strings.HasPrefix(img.URI, "data:") {
			return errors.New("贴图必须嵌入 GLB")
		}
	}
	if hasBin || size > 20+n {
		var chunk [8]byte
		if _, err := io.ReadFull(f, chunk[:]); err != nil {
			return errors.New("BIN 块不完整")
		}
		chunkSize := int64(u32(chunk[:4]))
		if string(chunk[4:]) != "BIN\x00" || chunkSize%4 != 0 || 28+n+chunkSize != size {
			return errors.New("BIN 块长度或类型不匹配")
		}
		for _, b := range doc.Buffers {
			if b.URI == "" && (b.ByteLength <= 0 || b.ByteLength > chunkSize || chunkSize-b.ByteLength > 3) {
				return errors.New("嵌入缓冲区长度不匹配")
			}
		}
	}
	return nil
}

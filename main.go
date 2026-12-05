package main

import (
	"context"
	"embed"
	"flag"
	"log"
	"net"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"
)

//go:embed web/*
var web embed.FS

func env(key, fallback string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return fallback
}

func loopback(host string) bool {
	if host == "localhost" {
		return true
	}
	ip := net.ParseIP(host)
	return ip != nil && ip.IsLoopback()
}

func main() {
	addr := flag.String("addr", env("BW_ADDR", "127.0.0.1:8097"), "loopback HTTP address")
	data := flag.String("data", env("BW_DATA", "./data"), "数据目录（元数据 JSON + 产物）")
	flag.Parse()
	host, _, err := net.SplitHostPort(*addr)
	if err != nil || !loopback(host) {
		log.Fatal("use a loopback address, e.g. 127.0.0.1:8097")
	}
	if err := os.MkdirAll(*data, 0o700); err != nil {
		log.Fatal(err)
	}
	store, err := openStore(*data)
	if err != nil {
		log.Fatal(err)
	}
	defer store.close()
	if dirs, bytes, err := store.gc(); err != nil {
		log.Printf("清理孤儿产物失败：%v", err)
	} else if len(dirs) > 0 {
		log.Printf("清理了 %d 个无引用产物目录（%.1f MB）", len(dirs), float64(bytes)/1024/1024)
	}
	hub := newEventHub()
	server := &http.Server{Addr: *addr, Handler: (&app{store: store, data: *data, eventsHub: hub}).routes(), ReadHeaderTimeout: 5 * time.Second, ReadTimeout: 2 * time.Minute, IdleTimeout: 60 * time.Second}
	stop, done := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer done()
	go func() {
		<-stop.Done()
		ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		_ = server.Shutdown(ctx)
	}()
	log.Printf("模型版本工作台：http://%s/（数据目录 %s）", *addr, *data)
	if err := server.ListenAndServe(); err != http.ErrServerClosed {
		log.Fatal(err)
	}
}

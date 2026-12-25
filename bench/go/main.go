package main

/*
#include <stdlib.h>
#include "../common/bridge.h"
*/
import "C"
import (
	"bufio"
	"crypto/sha256"
	"fmt"
	"io"
	"math/bits"
	"net/http"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"time"
	"unsafe"
)

const prime int64 = 2147483647

func must(e error) {
	if e != nil {
		panic(e)
	}
}
func atoi(s string) int { n, e := strconv.Atoi(s); must(e); return n }
func rows(path string, f func([]string)) {
	r, e := os.Open(path)
	must(e)
	defer r.Close()
	sc := bufio.NewScanner(r)
	for sc.Scan() {
		f(strings.Split(sc.Text(), "\t"))
	}
	must(sc.Err())
}
func norm(s string) string {
	return strings.Map(func(r rune) rune {
		if r >= 'A' && r <= 'Z' {
			r += 32
		}
		return r
	}, strings.Trim(s, " "))
}

type row struct{ id, tag int }
type pair struct{ score, id int }

func main() {
	op, dir := os.Args[1], os.Args[2]
	n, w, port, delay := atoi(os.Args[4]), atoi(os.Args[5]), atoi(os.Args[6]), atoi(os.Args[7])
	start := time.Now()
	var db unsafe.Pointer
	if op == "search" || op == "cold-search" || op == "import" {
		path := C.CString(os.Args[3])
		q, e := os.ReadFile(os.Getenv("MB_BENCH_QUERY"))
		must(e)
		query := C.CString(string(q))
		db = C.mb_open(path, query)
		C.free(unsafe.Pointer(query))
		C.free(unsafe.Pointer(path))
		defer C.mb_close(db)
	}
	var candidates []row
	if op == "rank" {
		rows(filepath.Join(dir, "tracks.tsv"), func(r []string) { candidates = append(candidates, row{atoi(r[0]), atoi(r[5])}) })
	}
	if op == "search" {
		for i := 0; i < 32; i++ {
			C.mb_search(db, C.int(i))
		}
	}
	baseline := C.mb_mem_kib(0)
	z := time.Now()
	us := []int64{}
	total := int64(0)
	units := n
	digest := ""
	switch op {
	case "search", "cold-search":
		for i := 0; i < n; i++ {
			t := time.Now()
			total = (total + int64(C.mb_search(db, C.int(i)))) % prime
			us = append(us, time.Since(t).Microseconds())
		}
	case "import":
		units = 0
		rows(filepath.Join(dir, "imports.tsv"), func(r []string) {
			if units%500 == 0 {
				C.mb_begin(db)
			}
			s := C.CString(strings.Join([]string{norm(r[1]), norm(r[2]), norm(r[3]), r[4]}, "\x1f"))
			C.mb_insert(db, s)
			C.free(unsafe.Pointer(s))
			units++
			if units%500 == 0 {
				C.mb_commit(db)
			}
		})
		if units%500 != 0 {
			C.mb_commit(db)
		}
		total = int64(C.mb_count(db))
	case "rank":
		for q := 0; q < n; q++ {
			t := time.Now()
			mask := (q*7919 + 2731) & 65535
			best := [3]pair{{-99, 0}, {-99, 0}, {-99, 0}}
			for _, r := range candidates {
				s := 16*bits.OnesCount16(uint16(r.tag&mask)) - bits.OnesCount16(uint16(r.tag^mask)) + r.id%17
				b := pair{s, r.id}
				for k := 0; k < 3; k++ {
					if b.score > best[k].score || (b.score == best[k].score && b.id < best[k].id) {
						b, best[k] = best[k], b
					}
				}
			}
			for k, v := range best {
				total = (total + int64((k+1)*v.id)) % prime
			}
			us = append(us, time.Since(t).Microseconds())
		}
	case "hash":
		f, e := os.Open(filepath.Join(dir, "blob.bin"))
		must(e)
		defer f.Close()
		h := sha256.New()
		buf := make([]byte, 65536)
		units = 0
		for {
			n, e := f.Read(buf)
			if n > 0 {
				h.Write(buf[:n])
				units += n
			}
			if e == io.EOF {
				break
			}
			must(e)
		}
		digest = fmt.Sprintf("%x", h.Sum(nil))
	case "upload":
		var wg sync.WaitGroup
		dig := make([]string, w)
		counts := make([]int, w)
		us = make([]int64, w)
		for i := 0; i < w; i++ {
			wg.Add(1)
			go func(i int) {
				defer wg.Done()
				t := time.Now()
				f, e := os.Open(filepath.Join(dir, "blob.bin"))
				must(e)
				defer f.Close()
				dst, e := os.OpenFile(filepath.Join(filepath.Dir(os.Args[3]), fmt.Sprintf("upload-%d", i)), os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
				must(e)
				h := sha256.New()
				buf := make([]byte, 65536)
				for {
					n, e := f.Read(buf)
					if n > 0 {
						written, ew := dst.Write(buf[:n])
						must(ew)
						if written != n {
							panic("short write")
						}
						h.Write(buf[:n])
						counts[i] += n
					}
					if e == io.EOF {
						break
					}
					must(e)
				}
				must(dst.Sync())
				must(dst.Close())
				dig[i] = fmt.Sprintf("%x", h.Sum(nil))
				us[i] = time.Since(t).Microseconds()
			}(i)
		}
		wg.Wait()
		units = 0
		digest = dig[0]
		for i, v := range dig {
			if v != digest {
				panic("different upload hashes")
			}
			units += counts[i]
		}
	case "http":
		us = make([]int64, n)
		vals := make([]int64, n)
		jobs := make(chan int)
		var wg sync.WaitGroup
		client := http.Client{Timeout: 10 * time.Second, Transport: &http.Transport{DisableKeepAlives: true}}
		for j := 0; j < w; j++ {
			wg.Add(1)
			go func() {
				defer wg.Done()
				for i := range jobs {
					t := time.Now()
					res, e := client.Get(fmt.Sprintf("http://127.0.0.1:%d/track/%d?delay=%d", port, i, delay))
					must(e)
					b, e := io.ReadAll(res.Body)
					res.Body.Close()
					must(e)
					if res.StatusCode != 200 {
						panic(res.Status)
					}
					vals[i] = int64(atoi(string(b)))
					us[i] = time.Since(t).Microseconds()
				}
			}()
		}
		for i := 0; i < n; i++ {
			jobs <- i
		}
		close(jobs)
		wg.Wait()
		for _, v := range vals {
			total = (total + v) % prime
		}
	case "startup":
		units = 1
	default:
		panic(op)
	}
	elapsed := time.Since(z).Microseconds()
	if digest == "" {
		digest = strconv.FormatInt(total, 10)
	}
	fmt.Printf("%s\t%d\t%d\t%d\n", digest, units, z.Sub(start).Microseconds(), elapsed)
	for i, v := range us {
		if i != 0 {
			fmt.Print(",")
		}
		fmt.Print(v)
	}
	fmt.Println()
	fmt.Printf("%d\t%d\n", baseline, C.mb_mem_kib(1))
}

use std::{
    env,
    ffi::{c_char, c_void, CString},
    fs::{self, File},
    io::{BufRead, BufReader, Read, Write},
    net::TcpStream,
    path::Path,
    sync::{
        atomic::{AtomicUsize, Ordering},
        Arc,
    },
    thread,
    time::{Duration, Instant},
};
const P: u64 = 2147483647;
#[link(name = "mbbench")]
extern "C" {
    fn mb_open(path: *const c_char, query: *const c_char) -> *mut c_void;
    fn mb_mem_kib(peak: i32) -> i64;
    fn mb_search(db: *mut c_void, q: i32) -> i64;
    fn mb_begin(db: *mut c_void);
    fn mb_commit(db: *mut c_void);
    fn mb_insert(db: *mut c_void, k: *const c_char);
    fn mb_count(db: *mut c_void) -> i32;
    fn mb_close(db: *mut c_void);
}
#[link(name = "crypto")]
extern "C" {
    fn EVP_MD_CTX_new() -> *mut c_void;
    fn EVP_sha256() -> *const c_void;
    fn EVP_DigestInit_ex(ctx: *mut c_void, md: *const c_void, engine: *mut c_void) -> i32;
    fn EVP_DigestUpdate(ctx: *mut c_void, b: *const c_void, n: usize) -> i32;
    fn EVP_DigestFinal_ex(ctx: *mut c_void, b: *mut u8, n: *mut u32) -> i32;
    fn EVP_MD_CTX_free(ctx: *mut c_void);
}
fn lines<F: FnMut(&[&str])>(path: &Path, mut f: F) {
    let mut r = BufReader::new(File::open(path).unwrap());
    let mut l = String::new();
    while r.read_line(&mut l).unwrap() != 0 {
        let a: Vec<_> = l.trim_end_matches('\n').split('\t').collect();
        f(&a);
        l.clear()
    }
}
fn norm(s: &str) -> String {
    s.trim_matches(' ').to_ascii_lowercase()
}
fn main() {
    let a: Vec<_> = env::args().collect();
    let op = a[1].as_str();
    let dir = Path::new(&a[2]);
    let n: usize = a[4].parse().unwrap();
    let w: usize = a[5].parse().unwrap();
    let port: u16 = a[6].parse().unwrap();
    let delay: usize = a[7].parse().unwrap();
    let start = Instant::now();
    let mut db = std::ptr::null_mut();
    if op == "import" || op == "search" || op == "cold-search" {
        let p = CString::new(&a[3][..]).unwrap();
        let sql = CString::new(fs::read(env::var("MB_BENCH_QUERY").unwrap()).unwrap()).unwrap();
        db = unsafe { mb_open(p.as_ptr(), sql.as_ptr()) }
    }
    let mut cand: Vec<(u32, u32)> = vec![];
    if op == "rank" {
        lines(&dir.join("tracks.tsv"), |a| {
            cand.push((a[0].parse().unwrap(), a[5].parse().unwrap()))
        })
    }
    if op == "search" {
        for i in 0..32 {
            unsafe {
                mb_search(db, i);
            }
        }
    }
    let baseline = unsafe { mb_mem_kib(0) };
    let z = Instant::now();
    let mut total = 0u64;
    let mut digest = String::new();
    let mut units = n;
    let mut samples = vec![];
    match op {
        "search" | "cold-search" => {
            for q in 0..n {
                let t = Instant::now();
                total = (total + unsafe { mb_search(db, q as i32) } as u64) % P;
                samples.push(t.elapsed().as_micros())
            }
        }
        "import" => {
            units = 0;
            lines(&dir.join("imports.tsv"), |a| {
                if units % 500 == 0 {
                    unsafe { mb_begin(db) }
                }
                let k = CString::new(format!(
                    "{}\x1f{}\x1f{}\x1f{}",
                    norm(a[1]),
                    norm(a[2]),
                    norm(a[3]),
                    a[4]
                ))
                .unwrap();
                unsafe { mb_insert(db, k.as_ptr()) };
                units += 1;
                if units % 500 == 0 {
                    unsafe { mb_commit(db) }
                }
            });
            if units % 500 != 0 {
                unsafe { mb_commit(db) }
            };
            total = unsafe { mb_count(db) } as u64
        }
        "rank" => {
            for q in 0..n {
                let t = Instant::now();
                let mask = (q as u32 * 7919 + 2731) & 65535;
                let mut best = [(-99i32, 0i32); 3];
                for &(i, tag) in &cand {
                    let score = 16 * (tag & mask).count_ones() as i32
                        - (tag ^ mask).count_ones() as i32
                        + (i % 17) as i32;
                    let mut x = (score, -(i as i32));
                    for item in best.iter_mut() {
                        if x > *item {
                            std::mem::swap(item, &mut x)
                        }
                    }
                }
                for (j, (_, neg)) in best.iter().enumerate() {
                    total = (total + (j as u64 + 1) * (-neg) as u64) % P
                }
                samples.push(t.elapsed().as_micros())
            }
        }
        "hash" => {
            let mut f = File::open(dir.join("blob.bin")).unwrap();
            let mut buf = [0u8; 65536];
            let mut dig = [0u8; 32];
            let mut outlen = 0u32;
            units = 0;
            unsafe {
                let c = EVP_MD_CTX_new();
                assert!(!c.is_null());
                assert_eq!(EVP_DigestInit_ex(c, EVP_sha256(), std::ptr::null_mut()), 1);
                loop {
                    let k = f.read(&mut buf).unwrap();
                    if k == 0 {
                        break;
                    }
                    assert_eq!(EVP_DigestUpdate(c, buf.as_ptr().cast(), k), 1);
                    units += k;
                }
                assert_eq!(EVP_DigestFinal_ex(c, dig.as_mut_ptr(), &mut outlen), 1);
                assert_eq!(outlen, 32);
                EVP_MD_CTX_free(c);
            }
            digest = dig.iter().map(|b| format!("{:02x}", b)).collect()
        }
        "upload" => {
            let mut handles = vec![];
            for i in 0..w {
                let input = dir.join("blob.bin");
                let dest = Path::new(&a[3])
                    .parent()
                    .unwrap()
                    .join(format!("upload-{}", i));
                handles.push(thread::spawn(move || {
                    let t = Instant::now();
                    let mut f = File::open(input).unwrap();
                    let mut d = fs::OpenOptions::new()
                        .create_new(true)
                        .write(true)
                        .open(dest)
                        .unwrap();
                    let mut buf = [0u8; 65536];
                    let mut dig = [0u8; 32];
                    let mut outlen = 0u32;
                    let mut len = 0;
                    unsafe {
                        let c = EVP_MD_CTX_new();
                        assert!(!c.is_null());
                        assert_eq!(EVP_DigestInit_ex(c, EVP_sha256(), std::ptr::null_mut()), 1);
                        loop {
                            let k = f.read(&mut buf).unwrap();
                            if k == 0 {
                                break;
                            }
                            d.write_all(&buf[..k]).unwrap();
                            assert_eq!(EVP_DigestUpdate(c, buf.as_ptr().cast(), k), 1);
                            len += k
                        }
                        d.sync_all().unwrap();
                        drop(d);
                        assert_eq!(EVP_DigestFinal_ex(c, dig.as_mut_ptr(), &mut outlen), 1);
                        assert_eq!(outlen, 32);
                        EVP_MD_CTX_free(c);
                    }
                    let hex: String = dig.iter().map(|b| format!("{:02x}", b)).collect();
                    (hex, len, t.elapsed().as_micros())
                }));
            }
            units = 0;
            for h in handles {
                let (hex, c, us) = h.join().unwrap();
                if digest.is_empty() {
                    digest = hex
                } else {
                    assert_eq!(hex, digest)
                }
                units += c;
                samples.push(us)
            }
        }
        "http" => {
            let seq = Arc::new(AtomicUsize::new(0));
            let mut hs = vec![];
            for _ in 0..w {
                let seq = seq.clone();
                hs.push(thread::spawn(move||{let mut out=vec![];loop{let i=seq.fetch_add(1,Ordering::Relaxed);if i>=n{break};let t=Instant::now();let mut st=TcpStream::connect(("127.0.0.1",port)).unwrap();st.set_read_timeout(Some(Duration::from_secs(10))).unwrap();st.set_write_timeout(Some(Duration::from_secs(10))).unwrap();write!(st,"GET /track/{}?delay={} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n",i,delay).unwrap();let mut s=String::new();st.read_to_string(&mut s).unwrap();let(h,b)=s.split_once("\r\n\r\n").unwrap();assert_eq!(h.split_whitespace().nth(1),Some("200"));out.push((b.parse::<u64>().unwrap(),t.elapsed().as_micros()))}out}))
            }
            for h in hs {
                for (v, u) in h.join().unwrap() {
                    total = (total + v) % P;
                    samples.push(u)
                }
            }
        }
        "startup" => units = 1,
        _ => panic!("unknown operation"),
    }
    let elapsed = z.elapsed().as_micros();
    if !db.is_null() {
        unsafe { mb_close(db) }
    }
    if digest.is_empty() {
        digest = total.to_string()
    }
    println!(
        "{}\t{}\t{}\t{}",
        digest,
        units,
        (z - start).as_micros(),
        elapsed
    );
    println!(
        "{}",
        samples
            .iter()
            .map(u128::to_string)
            .collect::<Vec<_>>()
            .join(",")
    );
    println!("{}\t{}", baseline, unsafe { mb_mem_kib(1) });
}

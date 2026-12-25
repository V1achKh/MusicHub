"""One strict HTTPS GET in a short-lived process. Input: approved request, stdout: bytes."""
import hashlib, http.client, ipaddress, json, socket, ssl, sys, time
from urllib.parse import urlsplit

def validate_request(url,hosts):
    u=urlsplit(url)
    if u.scheme!="https" or not u.hostname or u.hostname not in hosts or u.port not in (443,None) or u.username or u.password or u.query or u.fragment or any(c in url for c in ("\r","\n","\\"," ","\t")):
        raise ValueError("Invalid reviewed asset URL")
    if len(url)>4096 or not u.path.startswith("/") or u.path.startswith("//") or not u.path.lower().endswith((".wav",".flac",".mp3",".ogg",".m4a")):
        raise ValueError("Expected reviewed direct audio path")
    return u
def approved_addresses(host):
    addrs=socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)
    if not addrs:raise ValueError("No allowed address")
    clean=[]
    for fam,typ,proto,_,addr in addrs:
        ip=ipaddress.ip_address(addr[0])
        if (ip.version==6 and ip not in ipaddress.ip_network("2000::/3")) or not ip.is_global or ip.is_multicast or ip.is_unspecified or getattr(ip,"ipv4_mapped",None) or getattr(ip,"sixtofour",None) or getattr(ip,"teredo",None):
            raise ValueError("Source must resolve exclusively to global unicast addresses")
        clean.append((fam,typ,proto,addr))
    return clean
def transfer(r,out):
    u=validate_request(r["url"],r["hosts"]);host=u.hostname
    ctx=ssl.create_default_context()
    fam,typ,proto,addr=approved_addresses(host)[0]
    # Connect to the checked numeric address, then verify TLS certificate & SNI for reviewed hostname.
    raw=socket.socket(fam,typ,proto);raw.settimeout(8)
    conn=http.client.HTTPSConnection(host,timeout=8,context=ctx)
    try:
        raw.connect(addr);conn.sock=ctx.wrap_socket(raw,server_hostname=host)
        conn.request("GET",u.path,headers={"Accept":"audio/*, application/octet-stream","Accept-Encoding":"identity","User-Agent":"MusicHub/1 licensed-file"})
        resp=conn.getresponse()
        if resp.status!=200:raise ValueError("Source not available; redirects forbidden")
        ct=resp.getheader("Content-Type","").split(";")[0].strip().lower()
        if not (ct.startswith("audio/") or ct=="application/octet-stream"):raise ValueError("Response is not a direct audio file")
        if resp.getheader("Content-Encoding","identity").lower()!="identity":raise ValueError("Unexpected content encoding")
        length=resp.getheader("Content-Length")
        if length is not None and int(length)!=r["size"]:raise ValueError("Content length mismatch")
        sha=hashlib.sha256();n=0;deadline=time.monotonic()+80
        while n<=r["size"]:
            if time.monotonic()>deadline:raise ValueError("Acquisition timed out")
            chunk=resp.read(min(65536,r["size"]-n+1))
            if not chunk:break
            n+=len(chunk)
            if n>r["size"]:raise ValueError("File exceeds permitted size")
            out.write(chunk);sha.update(chunk)
        if n!=r["size"] or sha.hexdigest()!=r["sha256"]:raise ValueError("File does not match approved asset")
    finally:conn.close();raw.close()

if __name__=="__main__":
    try:transfer(json.load(sys.stdin),sys.stdout.buffer)
    except Exception:sys.exit(1)

"""Receive a bounded stream and inspect it as data. Never execute or extract the upload."""
from __future__ import annotations
import hashlib, json, os, shutil, subprocess, wave, struct, tempfile
from pathlib import Path
from contextlib import suppress

def copy_limited(src,dst,limit,expected,*,until_eof=False):
    if isinstance(expected,bool) or not isinstance(expected,int) or expected<=0 or expected>limit:raise ValueError("Invalid size")
    sha=hashlib.sha256();n=0
    while n<expected:
        chunk=src.read(min(128*1024,expected-n))
        if not isinstance(chunk,bytes) or not chunk:raise ValueError("Truncated input")
        if len(chunk)>expected-n:raise ValueError("Input exceeds declared size")
        n+=len(chunk);sha.update(chunk);dst.write(chunk)
    # HTTP server request bodies may be persistent: never read past Content-Length there.
    if until_eof and src.read(1):raise ValueError("Input exceeds declared size")
    dst.flush();os.fsync(dst.fileno())
    return sha.hexdigest()

def inspect(path):
    with open(path,"rb") as f:header=f.read(32)
    if header.startswith(b"fLaC"):kind="flac"
    elif header[:4] in (b"RIFF",b"RF64") and header[8:12]==b"WAVE":kind="wav"
    elif header[:4]==b"OggS":kind="ogg"
    elif header[4:8]==b"ftyp" and header[8:12] in (b"M4A ",b"isom",b"mp42",b"mp41",b"M4B "):kind="m4a"
    elif header[:3]==b"ID3" or (len(header)>2 and header[0]==255 and header[1]&224==224):kind="mp3"
    else:raise ValueError("Unsupported audio container (expected WAV, FLAC, MP3, M4A or Ogg)")
    program=shutil.which("ffprobe")
    if program:
        try:
            fmt={"m4a":"mov"}.get(kind,kind)
            with tempfile.TemporaryFile() as output:
                result=subprocess.run([program,"-v","error","-max_alloc","33554432","-protocol_whitelist","file","-format_whitelist",fmt,"-f",fmt,"-probesize","1048576","-analyzeduration","2000000","-show_entries","stream=codec_type,codec_name,duration:format=duration:format_tags=artist,album,title,genre,date,track,disc","-of","json","-i",str(path)],stdin=subprocess.DEVNULL,stdout=output,stderr=subprocess.DEVNULL,timeout=8,check=False,env={"LANG":"C"})
                if result.returncode or output.tell()>65536:raise ValueError("Audio validation failed")
                output.seek(0)
                obj=json.loads(output.read(65536))
            streams=obj.get("streams",[]);audio=[s for s in streams if s.get("codec_type")=="audio"]
            if not audio or len(streams)>8:raise ValueError("No supported audio stream")
            dur=float(obj.get("format",{}).get("duration") or audio[0].get("duration") or 0)
            if not 0<dur<=24*3600:raise ValueError("Invalid duration")
            codecs={"wav":{"pcm_s16le","pcm_s24le","pcm_s32le","pcm_u8","pcm_f32le","pcm_f64le"},"flac":{"flac"},"mp3":{"mp3"},"ogg":{"vorbis","opus","flac"},"m4a":{"aac","alac"}}
            if audio[0].get("codec_name") not in codecs[kind]:raise ValueError("Unsupported audio codec")
            tags={k.lower():str(v)[:512] for k,v in obj.get("format",{}).get("tags",{}).items()}
            return {"format":kind,"duration":dur,"codec":audio[0]["codec_name"],"tags":tags}
        except (subprocess.TimeoutExpired,subprocess.SubprocessError,json.JSONDecodeError,OverflowError,OSError) as exc:raise ValueError("Media probe failed") from exc
    if kind!="wav":raise ValueError("Install ffprobe to validate this audio format")
    try:
        with wave.open(str(path),"rb") as w:
            dur=w.getnframes()/w.getframerate()
            if not 0<dur<=24*3600 or not 1<=w.getnchannels()<=8 or w.getsampwidth() not in (1,2,3,4):raise ValueError("Invalid PCM WAV")
            w.setpos(w.getnframes()-1)
            if len(w.readframes(1))!=w.getnchannels()*w.getsampwidth():raise ValueError("Truncated WAV")
            return {"format":kind,"duration":dur,"codec":"pcm","tags":{}}
    except (wave.Error,EOFError,ZeroDivisionError,struct.error) as exc:raise ValueError("Invalid PCM WAV") from exc

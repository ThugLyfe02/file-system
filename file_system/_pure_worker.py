"""Child process: allowlisted, pure functions only."""
import hashlib
import json
import re
import sys

def limits():
    try:
        import resource
    except ImportError:
        return
    resource.setrlimit(resource.RLIMIT_CPU,(2,2))
    resource.setrlimit(resource.RLIMIT_FSIZE,(32768,32768))
    resource.setrlimit(resource.RLIMIT_NOFILE,(32,32))
    if hasattr(resource,"RLIMIT_AS"):
        resource.setrlimit(resource.RLIMIT_AS,(256*1024*1024,256*1024*1024))

def main():
    limits()
    raw=sys.stdin.buffer.read(32001)
    if len(raw)>32000:
        raise ValueError("oversized request")
    request=json.loads(raw)
    name,payload=request["name"],request["payload"]
    if name=="checksum":
        data=json.dumps(payload,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False)
        value={"sha256":hashlib.sha256(data.encode()).hexdigest()}
    elif name in {"word-count","extract-terms"}:
        if not isinstance(payload,dict) or set(payload)!={"text"} or not isinstance(payload["text"],str):
            raise ValueError("text object required")
        if len(payload["text"].encode())>16000:
            raise ValueError("text too long")
        if name=="word-count":
            value={"words":len(payload["text"].split())}
        else:
            value={"terms":sorted(set(re.findall(r"[a-z0-9]{2,}",payload["text"].lower())))[:100]}
    else:
        raise ValueError("unknown capability")
    sys.stdout.write(json.dumps(value,sort_keys=True,separators=(",",":")))

if __name__=="__main__":
    main()

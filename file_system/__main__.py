"""Local demo and HTTP service entry point."""
import argparse
import json
import tempfile
from pathlib import Path
from .kernel import Kernel, Principal
from .identity import TokenDirectory
from .http_api import serve
from .gateway import Gateway, local_services

def demo():
    with tempfile.TemporaryDirectory() as folder:
        k = Kernel(Path(folder)/"demo.db")
        admin = Principal("demo", "admin", "admin")
        reviewer = Principal("demo", "reviewer", "reviewer")
        agent = Principal("demo", "analyst", "agent", "analyze")
        manager = Principal("demo", "manager", "orchestrator", "coordinate")
        path = "/company/analyze/brief"
        k.put(agent, path, "Enterprise renewal analysis: retain verified evidence.",
              source="demo:brief", expected_version=0)
        k.promote(reviewer, path, expected_version=1, reason="Reviewed demo content")
        metrics = dict.fromkeys(("quality","reliability","efficiency","governance","collaboration"), 90)
        k.assess(reviewer, agent.subject, metrics)
        k.set_budget(admin, agent.subject, 10)
        gateway = Gateway(k, local_services())
        k.submit(manager, "analyze-renewal", "analyze", {"query": "renewal"})
        task = k.claim(agent)
        context = k.context(agent, task["payload"]["query"])
        result = gateway.invoke(agent, "demo-call", "checksum", context)
        k.complete(agent, task["task_id"], task["fence"], result)
        print(json.dumps({"context": context, "trust": k.trust(agent), "call": result,
                          "integrity": k.verify(admin)}, indent=2))

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("demo")
    server = commands.add_parser("serve")
    server.add_argument("--database", required=True)
    server.add_argument("--identities", required=True)
    server.add_argument("--port", type=int, default=8765)
    server.add_argument("--artifact-keys", help="Optional private key-ring JSON path")
    server.add_argument("--capability-key", help="Optional private binary capability HMAC key")
    server.add_argument("--effect-db")
    server.add_argument("--effect-key",help="Private binary HMAC receipt key")
    server.add_argument("--effect-sink-id")
    heal=commands.add_parser("heal",help="Run tenant-scoped watchdog as an explicitly trusted host operator")
    heal.add_argument("--database",required=True)
    heal.add_argument("--tenant",required=True)
    heal.add_argument("--subject",required=True)
    heal.add_argument("--interval",type=int,default=30)
    heal.add_argument("--iterations",type=int,default=1,help="0 runs continuously until interrupted")
    args = parser.parse_args()
    if args.command == "demo":
        demo()
    elif args.command=="heal":
        import time
        from .healing import Healing
        from .kernel import integer
        integer(args.interval,1,3600)
        integer(args.iterations,0,1000000)
        kernel=Kernel(args.database)
        operator=Principal(args.tenant,args.subject,"admin")
        desk=Healing(kernel)
        count=0
        cursor=""
        while args.iterations==0 or count<args.iterations:
            result=desk.sweep(operator,after=cursor)
            print(json.dumps(result),flush=True)
            cursor=result["next_after"] or ""
            count+=1
            if args.iterations==0 or count<args.iterations:
                time.sleep(args.interval)
    else:
        kernel=Kernel(args.database)
        vault=None
        if args.artifact_keys:
            from .vault import Vault,KeyRing
            vault=Vault(kernel,KeyRing.load(args.artifact_keys))
        capabilities=None
        if args.capability_key:
            from .capability import CapabilityBroker
            capabilities=CapabilityBroker.load(kernel,args.capability_key)
        outbox=None
        options=(args.effect_db,args.effect_key,args.effect_sink_id)
        if any(options):
            if not all(options):
                parser.error("all three effect configuration options required")
            from .effect_sink import EffectSink
            from .outbox import Outbox
            keypath=Path(args.effect_key)
            if keypath.stat().st_mode & 0o077:
                parser.error("effect key must be private")
            if Path(args.effect_db).resolve()==Path(args.database).resolve():
                parser.error("effect DB must be separate")
            outbox=Outbox(kernel,EffectSink(args.effect_db,args.effect_sink_id,keypath.read_bytes(),clock=kernel.clock))
        serve(kernel, TokenDirectory.load(args.identities), args.port,vault=vault,capabilities=capabilities,outbox=outbox)

if __name__ == "__main__":
    main()

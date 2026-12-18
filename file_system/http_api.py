"""Loopback-only reference HTTP API. Put behind an authenticated TLS ingress for deployments."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from .policy import Denied, Invalid, Conflict, IntegrityError
from .gateway import Gateway, local_services
from .kernel import canonical

MAX_REQUEST = 128_000

def application(kernel, identities, *, vault=None, capabilities=None, outbox=None):
    gateway = Gateway(kernel, local_services(),capabilities=capabilities)
    from .inference import InferenceBroker
    from .planner import Planner
    inference=InferenceBroker(kernel)
    planner=Planner(kernel)
    from .manifest import Registry
    from .vibe import Performance,strategic_intake
    from .consolidation import Consolidation
    from .freshness import report
    registry=Registry(kernel)
    performance=Performance(kernel)
    consolidation=Consolidation(kernel)
    # No dynamic method names or caller-supplied principals.
    routes = {
        "/v1/memory/put": kernel.put, "/v1/memory/read": kernel.read,
        "/v1/memory/promote": kernel.promote, "/v1/context": kernel.context, "/v1/context/hybrid": kernel.hybrid_context, "/v1/graph/explore": kernel.explore_graph, "/v1/facts/resolve": kernel.resolve_fact,
        "/v1/trust/assess": kernel.assess, "/v1/trust/get": kernel.trust,
        "/v1/budget/set": kernel.set_budget, "/v1/tasks/submit": kernel.submit,
        "/v1/tasks/status": kernel.task_status, "/v1/tasks/renew": kernel.renew, "/v1/tasks/cancel": kernel.cancel, "/v1/tasks/claim": kernel.claim, "/v1/tasks/complete": kernel.complete,
        "/v1/service/invoke": gateway.invoke, "/v1/approval/request": kernel.request_approval, "/v1/approval/decide": kernel.decide_approval, "/v1/service/reconcile": gateway.reconcile,
        "/v1/audit/events": kernel.events, "/v1/audit/snapshot": kernel.snapshot, "/v1/ops/summary": kernel.operations, "/v1/audit/verify": kernel.verify,
    }

    routes.update({
        "/v1/inference/providers": inference.list, "/v1/inference/invoke": inference.invoke,
        "/v1/plans/propose": planner.propose, "/v1/plans/get": planner.get,
        "/v1/plans/approve": planner.approve, "/v1/plans/commit": planner.commit,
    })
    routes.update({
        "/v1/agents/propose":registry.propose,"/v1/agents/activate":registry.activate,
        "/v1/agents/get":registry.get,"/v1/agents/enforce":registry.enforce,
        "/v1/performance/review":performance.review,"/v1/performance/refresh":performance.refresh,
        "/v1/performance/rollup":performance.rollup,"/v1/agents/hold":performance.hold,
        "/v1/agents/release":performance.release,
        "/v1/consolidation/propose":consolidation.propose,"/v1/consolidation/get":consolidation.get,
        "/v1/consolidation/review":consolidation.review,
        "/v1/memory/freshness":lambda p: report(kernel,p),
    })
    from .improvement import ImprovementLab
    from .repair import RepairDesk
    from .decision_trace import explain_task,reconstruct
    from .policy_lab import evaluate as policy_evaluate,effective
    from .governance_signal import signals
    from .allocation import allocate
    from .counterfactual import compare
    lab=ImprovementLab(kernel)
    repair=RepairDesk(kernel)
    def advisory(p,fn,**kwargs):
        from .policy import require
        require(p,"admin","reviewer","orchestrator")
        return fn(**kwargs)
    routes.update({
        "/v1/experiments/compare":lambda p,**kw:advisory(p,compare,**kw),
        "/v1/improvement/propose":lab.propose,"/v1/improvement/get":lab.get,
        "/v1/improvement/qualify":lab.qualify,"/v1/improvement/endorse":lab.close,
        "/v1/repair/scan":repair.scan,"/v1/repair/preview":repair.preview,
        "/v1/repair/propose":repair.propose,"/v1/repair/review":repair.review,
        "/v1/decisions/explain":lambda p,**kw:explain_task(kernel,p,**kw),
        "/v1/memory/reconstruct":lambda p,**kw:reconstruct(kernel,p,**kw),
        "/v1/policy/evaluate":lambda p,**kw:policy_evaluate(kernel,p,**kw),
        "/v1/policy/effective":lambda p,**kw:effective(kernel,p,**kw),
        "/v1/performance/signals":lambda p,**kw:signals(kernel,p,**kw),
        "/v1/allocation/robust":lambda p,**kw:advisory(p,allocate,**kw),
    })
    from .circuit import status as circuit_status
    from .rsi import RSI
    from .healing import Healing
    from .digital_twin import profile,intervene
    from .mutation_lab import mutation_test
    from .knowledge_health import inspect as knowledge_inspect
    rsi=RSI(kernel)
    healing=Healing(kernel)
    routes.update({
        "/v1/healing/circuits":lambda p:circuit_status(kernel,p),
        "/v1/rsi/start":rsi.start,"/v1/rsi/status":rsi.status,"/v1/rsi/promote":rsi.promote,"/v1/rsi/stop":rsi.stop,
        "/v1/healing/sweep":healing.sweep,"/v1/healing/incidents":healing.list,"/v1/healing/close":healing.close,
        "/v1/healing/verify-recovery":healing.verify_recovery,"/v1/healing/attest-shutdown":healing.attest_worker_stopped,"/v1/healing/reconcile-inference":healing.reconcile_inference,
        "/v1/twin/profile":lambda p,**kw:profile(kernel,p,**kw),
        "/v1/twin/intervene":lambda p,**kw:advisory(p,intervene,**kw),
        "/v1/policy/mutate":lambda p,**kw:mutation_test(kernel,p,**kw),
        "/v1/knowledge/health":lambda p,**kw:knowledge_inspect(kernel,p,**kw),
    })
    def intake(p,**kwargs):
        from .policy import require
        require(p,"admin","orchestrator","reviewer")
        return strategic_intake(**kwargs)
    routes["/v1/performance/intake"]=intake
    if capabilities is not None:
        routes.update({"/v1/capabilities/issue":capabilities.issue,"/v1/capabilities/revoke":capabilities.revoke})
    if outbox is not None:
        routes.update({"/v1/effects/enqueue":outbox.enqueue,"/v1/effects/status":outbox.status,
                       "/v1/effects/dispatch":outbox.dispatch,"/v1/effects/contain":outbox.contain,
                       "/v1/effects/reconcile":outbox.reconcile})
    from .qualification import Qualification
    qualification=Qualification(kernel)
    routes.update({"/v1/qualification/register":qualification.register,
                   "/v1/qualification/evaluate":qualification.evaluate,
                   "/v1/qualification/status":qualification.status})
    from .forecast import Forecast
    from .immunity import assess as immunity_assess
    from .impact import analyze as impact_analyze
    forecast=Forecast(kernel)
    routes.update({"/v1/forecast/capture":forecast.capture,"/v1/forecast/settle":forecast.settle,
                   "/v1/forecast/status":forecast.status,"/v1/forecast/invalidate":forecast.invalidate,"/v1/forecast/calibration":forecast.calibration,
                   "/v1/healing/immunity":lambda p,**kw:immunity_assess(kernel,p,**kw),
                   "/v1/rsi/impact":lambda p,**kw:impact_analyze(kernel,p,**kw)})
    if outbox is not None:
        from .receipt_audit import inspect as inspect_receipts
        routes["/v1/effects/audit"]=lambda p,**kw:inspect_receipts(kernel,p,outbox.sink,**kw)
    from .shadow_study import ShadowStudy
    from .resilience_lab import RecoveryDrill
    from .research_portfolio import ResearchPortfolio
    from .recovery_genome import RecoveryGenome
    from .temporal_intelligence import compare as temporal_compare
    shadow=ShadowStudy(kernel)
    drill=RecoveryDrill(kernel)
    research=ResearchPortfolio(kernel)
    genome=RecoveryGenome(kernel)
    routes.update({"/v1/shadow/register":shadow.register,"/v1/shadow/approve":shadow.approve,
                   "/v1/shadow/close":shadow.close,"/v1/shadow/status":shadow.status,
                   "/v1/drills/register":drill.register,"/v1/drills/evaluate":drill.evaluate,"/v1/drills/status":drill.status,
                   "/v1/research/propose":research.propose,"/v1/research/review":research.review,"/v1/research/status":research.status,
                   "/v1/genome/propose":genome.propose,"/v1/genome/review":genome.review,"/v1/genome/status":genome.status,
                   "/v1/knowledge/temporal-diff":lambda p,**kw:temporal_compare(kernel,p,**kw)})
    from .lineage import Lineage
    from .fitness import Fitness
    from .research_diagnostics import diagnose
    from .decision_regret import analyze as regret_analyze, cohort as regret_cohort
    from .knowledge_survival import inspect as survival_inspect
    lineage=Lineage(kernel)
    fitness=Fitness(kernel)
    routes.update({"/v1/lineage/history":lineage.history,"/v1/lineage/propose":lineage.propose,
                   "/v1/lineage/review":lineage.review,"/v1/lineage/status":lineage.status,
                   "/v1/decision/opportunity":lambda p,**kw:regret_analyze(kernel,p,**kw),
                   "/v1/decision/opportunity-cohort":lambda p,**kw:regret_cohort(kernel,p,**kw),
                   "/v1/knowledge/survival":lambda p,**kw:survival_inspect(kernel,p,**kw),
                   "/v1/fitness/register":fitness.register,"/v1/fitness/evaluate":fitness.evaluate,
                   "/v1/fitness/status":fitness.status,
                   "/v1/research/diagnostics":lambda p,**kw:diagnose(kernel,p,**kw)})
    from .maintenance import Maintenance, preview as maintenance_preview
    from .incident_experience import inspect as incident_experience
    from .fitness_attribution import analyze as fitness_attribution
    from .recovery_cadence import compare as recovery_cadence
    maintenance=Maintenance(kernel)
    routes.update({"/v1/healing/experience":lambda p,**kw:incident_experience(kernel,p,**kw),
                   "/v1/knowledge/maintenance-preview":lambda p,**kw:maintenance_preview(kernel,p,**kw),
                   "/v1/knowledge/maintenance-propose":maintenance.propose,
                   "/v1/knowledge/maintenance-review":maintenance.review,
                   "/v1/knowledge/maintenance-status":maintenance.status,
                   "/v1/fitness/attribution":lambda p,**kw:fitness_attribution(kernel,p,**kw),
                   "/v1/drills/cadence-compare":recovery_cadence})
    from .intelligence_debt import inspect as debt_inspect, compare as debt_compare, triage as debt_triage
    from .learning_yield import analyze as learning_yield
    from .generation_persistence import analyze as generation_persistence
    from .evidence_archive import measure as archive_measure
    from .historical_replay import analyze as historical_replay
    from .recovery_tournament import compare as recovery_tournament
    routes.update({"/v1/debt/inspect":lambda p,**kw:debt_inspect(kernel,p,**kw),
                   "/v1/debt/compare":lambda p,**kw:debt_compare(kernel,p,**kw),
                   "/v1/debt/triage":lambda p,**kw:debt_triage(kernel,p,**kw),
                   "/v1/fitness/learning-yield":lambda p,**kw:learning_yield(kernel,p,**kw),
                   "/v1/rsi/persistence":lambda p,**kw:generation_persistence(kernel,p,**kw),
                   "/v1/evidence/archive-measure":lambda p,**kw:archive_measure(kernel,p,**kw),
                   "/v1/fitness/historical-replay":lambda p,**kw:historical_replay(kernel,p,**kw),
                   "/v1/drills/recovery-tournament":recovery_tournament})
    if vault is not None:
        routes.update({"/v1/artifacts/put":vault.put,"/v1/artifacts/read":vault.read,
                       "/v1/artifacts/promote":vault.promote,"/v1/artifacts/metrics":vault.metrics})

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(10)

        def log_message(self, fmt, *args):
            # Avoid exposing request paths or credentials in default access logs.
            return

        def respond(self, status, value):
            body = canonical(value).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            assets={"/console":("index.html","text/html; charset=utf-8"),
                    "/console/style.css":("style.css","text/css; charset=utf-8"),
                    "/console/app.js":("app.js","text/javascript; charset=utf-8")}
            if self.path in assets:
                name,mime=assets[self.path]
                body=(Path(__file__).with_name("console")/name).read_bytes()
                self.send_response(200)
                self.send_header("Content-Type",mime)
                self.send_header("Cache-Control","no-store")
                self.send_header("X-Content-Type-Options","nosniff")
                self.send_header("Referrer-Policy","no-referrer")
                self.send_header("X-Frame-Options","DENY")
                self.send_header("Content-Security-Policy","default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
                self.send_header("Content-Length",str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path == "/health":
                self.respond(200, {"status": "alive"})
            else:
                self.respond(404, {"error": "not_found"})

        def do_POST(self):
            try:
                p = identities.authenticate(self.headers.get("Authorization"))
            except Denied:
                self.respond(401, {"error": "unauthenticated"})
                return
            try:
                route = routes.get(self.path)
                if route is None:
                    self.respond(404, {"error": "not_found"})
                    return
                if self.headers.get("Transfer-Encoding"):
                    raise Invalid("transfer encoding unsupported")
                if self.headers.get_content_type() != "application/json":
                    raise Invalid("JSON required")
                size = int(self.headers.get("Content-Length", "-1"))
                if not 0 <= size <= MAX_REQUEST:
                    self.respond(413, {"error": "invalid_size"})
                    return
                def no_duplicates(pairs):
                    result = {}
                    for key, value in pairs:
                        if key in result:
                            raise Invalid("duplicate JSON key")
                        result[key] = value
                    return result
                body = json.loads(self.rfile.read(size), object_pairs_hook=no_duplicates,
                                  parse_constant=lambda v: (_ for _ in ()).throw(Invalid("non-finite number")))
                if not isinstance(body, dict) or "p" in body:
                    raise Invalid("invalid request object")
                # Checkpoint verification accepts only local/offline key material.
                if self.path == "/v1/audit/verify" and body:
                    raise Invalid("checkpoint validation is local only")
                self.respond(200, {"data": route(p, **body)})
            except Denied:
                self.respond(403, {"error": "forbidden"})
            except Conflict:
                self.respond(409, {"error": "conflict"})
            except (Invalid, TypeError, ValueError, OverflowError):
                self.respond(400, {"error": "invalid_request"})
            except IntegrityError:
                self.respond(500, {"error": "integrity_failure"})
            except Exception:
                self.respond(500, {"error": "internal_error"})
    return Handler

def serve(kernel, identities, port=8765, *, vault=None, capabilities=None, outbox=None):
    server = ThreadingHTTPServer(("127.0.0.1", port), application(kernel, identities, vault=vault, capabilities=capabilities,outbox=outbox))
    with server:
        server.serve_forever()

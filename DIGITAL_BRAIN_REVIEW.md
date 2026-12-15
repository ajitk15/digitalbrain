# Digital Brain — Independent product review and implementation handoff for Claude

**Review date** 14 December 2026 · **Scope** Current working tree, excluding the documentation folder · **Decision** Controlled pilot with restrictions. Hold unrestricted production rollout.

## How to use this review

Claude, read this entire file before changing code. Start with section 7, especially source permissions. Use sections 11 and 16 as a work plan. The review covers product strategy, engineering work, and experiments. Only some items are defects. Check the current implementation first because this working tree already contained changes at review time. Preserve unrelated work. Use source, tests, templates and deployment assets to verify behavior independently of the documentation folder.

- **Observed** means directly seen in code, configuration, test results or browser captures. A code observation alone does not demonstrate production behavior.
- **Risk** means a plausible failure mode that needs measurement or verification. **Proposal** means a suggested product choice, target or design. Ratings are qualitative judgments.
- **P0** covers rollout blockers and immediate pilot priorities. **P1** covers adoption and expansion. **P2** covers differentiation after core outcomes are proven. The blocking conditions are specified separately.
- Work in small, reviewable changes. Add a failing regression test for a confirmed defect, fix it at the shared decision point, and run adjacent tests. Preserve existing grants, feature flags, approvals, audit trails and canonical links. Document any data migrations, backfill, rollback and operational dependencies.
- For each item report existing behavior, evidence, decision, files changed, tests run, remaining gaps and any production evidence still needed. Mark items already satisfied with evidence. Do not declare a live integration, compliance, usability or capacity target passed on the strength of mocked tests.
- The review does not authorize production access, external writes, paid model calls, live incident actions or changes to customer data. Use synthetic or approved fixtures for implementation and testing.

## 1. Executive summary

Digital Brain has the potential to become an enterprise AI-powered application intelligence and engineering operations platform. Its strongest proposition is connecting organizational knowledge, software engineering and production operations. Prioritize product simplification, information security, measurable AI accuracy and production resilience before adding more major features.

| Area | Rating | Assessment |
|---|---:|---|
| Product vision | 9/10 | Strong enterprise relevance |
| Functional capabilities | 8/10 | Considerable breadth |
| Architecture | 8/10 | Solid engineering foundation |
| AI and knowledge intelligence | 7.5/10 | Promising, needs broader validation |
| UI and visual design | 6.5/10 | Professional but dense |
| Ease of use | 6/10 | Requires product familiarity |
| Security and governance | 7/10 | Strong foundations with critical gaps |
| Enterprise scalability | 6/10 | Designed for scale, needs proof |
| Operational readiness | 6.5/10 | Good controls, resilience needs validation |
| Enterprise production readiness | 6.5/10 | Suitable for controlled pilots |

| Scenario | Recommendation |
|---|---|
| Product demonstration | Ready with sample data |
| Internal engineering evaluation | Ready |
| Controlled enterprise pilot | Ready with restrictions on data, membership and actions |
| Department production | Conditional on security, recovery, quality and load evidence |
| Enterprise-wide production | Hold |
| Multi-customer commercial SaaS | Hold pending isolation and operational assurance |
| Highly regulated deployments | Require further assurance and applicable customer-specific review |

A pilot today should use approved data that every participating application member may see, with limited membership and human review. Prefer read-only analysis initially. Reassess before enabling write actions or introducing mixed-confidentiality data.

## 2. Product understanding

**Suggested positioning — Digital Brain, Enterprise Application Intelligence for Engineering and IT Operations.**

The product builds institutional memory for technology teams. It connects what an application does, how it is implemented, how it changed, what failed, how teams resolved it, what knowledge should be retained and who may access or act on it.

~~~text
SharePoint · Jira · ServiceNow · GitHub · Documents · Runbooks
                            ↓
            Ingestion, conversion and classification
                            ↓
           Knowledge graph and semantic retrieval
                            ↓
        AI reasoning, evidence, governance and review
                            ↓
      Knowledge              Code Factory          ServiceOps
      Understand             Engineer              Operate
                            ↓
            Reviewed feedback and learning
~~~

| Module | Role |
|---|---|
| Knowledge | Consolidate documents, repositories and other organizational information |
| Knowledge graph | Relate information, maintain versions and support publication |
| Chat | Answer contextual questions with evidence and citations |
| Code Factory | Analyse tickets, investigate code, propose changes and support approved pull requests |
| ServiceOps | Investigate incidents using past incidents, changes and operational evidence |
| Automation | Test and execute controlled operational workflows |
| Learning | Capture reviewed knowledge and improve future work |
| Administration | Manage organization, identity, grants and configuration |
| Governance | Approvals, auditing, retention, policy and usage controls |

The differentiator is connecting development knowledge with production experience. Preserve the separation between analysis and actions that change external systems. See [readiness](platform_core/readiness.py), [Code Factory](platform_core/code_factory.py) and [ServiceOps](platform_core/serviceops.py).

## 3. Who can use it?

| Persona | Main outcome | Current fit, estimated |
|---|---|---|
| Developers | Understand unfamiliar code, investigate and implement changes | Excellent |
| Production support | Investigate incidents and retrieve previous resolutions | Excellent |
| Application subject matter experts | Preserve and distribute expertise | Excellent |
| Technical leads | Review solutions and engineering decisions | Excellent |
| L2/L3 support | Reduce dependency on individual experts | Excellent |
| DevOps and SRE | Understand operational history and recurring failures | High |
| Solution architects | Understand application structure and dependencies | High |
| New joiners | Accelerate onboarding | High |
| QA engineers | Understand requirements, changes and testing impact | High |
| Application owners | Manage knowledge quality and operational readiness | High |
| Business analysts | Understand functionality and requirements | Moderate |
| Delivery managers | Monitor productivity, quality and outcomes | Moderate |
| CIOs and engineering leadership | Obtain portfolio intelligence | Limited today |

Potential adopters include IT services organizations, application development and maintenance providers, global capability centres, legacy estates, modernization programmes, teams with frequent employee transitions, managed service providers and enterprises with many portfolios.

**Best initial commercial use case** — Application Development and Maintenance (ADM). Measure knowledge-transfer cost, dependence on a few experienced staff, onboarding duration, repeated incidents, outdated documentation, reverse-engineering effort and knowledge loss during vendor transitions. This provides a concrete buying case for service delivery leaders.

## 4. Existing strengths to preserve

| Area | Strength or implementation to retain |
|---|---|
| Hierarchy | Organization → Portfolio → Product → Application |
| Isolation | Application grants and PostgreSQL row-level security support |
| Identity | SSO, SCIM and authenticator capabilities |
| Knowledge | Versioning, publication and source lifecycle |
| AI governance | Evidence, citations, budgets, masking and approvals |
| Engineering safety | Separate analysis, approval and delivery |
| Processing | Dedicated jobs and workers |
| Scaling | PostgreSQL, Redis, vector indexing and split deployment |
| Observability | Metrics, telemetry, service objectives and queue monitoring |
| Quality | Browser tests, regression benchmarks and CI checks |
| Security | Production hardening, document scanning and separated execution environments |

Keep the modular Django architecture. Scale individual workloads incrementally. Verify which capabilities are actually enabled in the target deployment. Implementation support alone does not establish effective production controls.

## 5. Look and feel

Observed in Chrome with a signed-in test owner and an application that had yet to complete setup. The captures show first-use behavior. Recheck with populated data and less privileged users. These relative image paths refer to local review artifacts in the original workspace. If this file is moved alone, the findings below remain usable.

| Screen | Local capture |
|---|---|
| Overview | [Dashboard](.runtime/dbreview-dashboard.png) |
| Application home | [Application](.runtime/dbreview-application.png) |
| Setup | [Onboarding](.runtime/dbreview-onboarding.png) |
| Questions | [Chat](.runtime/dbreview-chat.png) |
| Operations | [ServiceOps](.runtime/dbreview-serviceops.png) |
| Knowledge | [Graph](.runtime/dbreview-graph.png) |
| Source management | [Documents](.runtime/dbreview-documents.png) |

**Keep** the consistent indigo/blue palette, professional appearance, logical hierarchy, recognizable icons, primary actions, separation of modules, useful empty states, starter questions, setup progress and explanations of AI behavior.

| Observed issue or risk | User impact | Proposed improvement |
|---|---|---|
| Global navigation, organization tree, module tabs and sub-tabs compete | Too many contexts to learn | Simplify global and application navigation. Keep one clear active location |
| Small typography | Fatigue on dense screens | Increase body size and line height. Use a consistent heading and spacing scale |
| Persistent setup banners | Less room for work | Show one contextual setup status with an actionable link for owners |
| Extensive explanatory text | High reading burden | Short inline guidance with expandable details |
| Application opens into Graph when Knowledge is enabled | Technical first impression | Introduce an application home, preserving direct graph URLs |
| 15-step setup in the combined-purpose fixture | First-use friction | Offer purpose-specific quick setup with advanced controls available |
| Too many components share equal visual weight | Important information is hard to scan | Emphasize one main action, group secondary actions |
| Empty workspace | Value is hard to experience | Offer optional sample data and a guided demonstration |
| Deep sidebar tree | Navigation risk with hundreds of applications | Add permission-filtered application search, favorites and recent items |
| Broken logo in test capture | Reduced polish | Reproduce with default and custom brands. Verify image decoding and fallback before changing code |
| “Nothing is configured yet” alongside “2 of 15 done” | Contradictory status | Distinguish defaults from completed user tasks and derive copy and progress from the same state |

The application feels like an engineering administration console. Aim for a daily workspace that surfaces what each person needs next. The setup screen also placed the sixth knowledge-cycle card on a new row at the tested desktop width. Check wrapping at common sizes.

**Entry points** — [base template](templates/base.html), [application redirect and dashboard](platform_core/views.py#L296), [application navigation](templates/application_nav.html), [onboarding](templates/onboarding.html), [chat](templates/chat.html), [ServiceOps](templates/serviceops.html), [tokens](static/tokens.css), [legacy styles](static/app.css), [redesign](static/redesign.css), [logo response](platform_core/views.py#L123). Respect CSS layer precedence. Verify fixtures and network responses for the logo. The capture alone does not establish a production defect.

### Proposed application landing page

~~~text
Digital Brain       Search applications and knowledge          Profile
─────────────────────────────────────────────────────────────────────
Home           Payments Application            Knowledge updated 2h ago
Ask Brain      Ask anything about this application…
Knowledge      [Investigate incident] [Analyse ticket] [Add source]
Engineering
Operations     Knowledge health     Open incidents    Pending approvals
Activity
Settings       Your recent work                      Recommended actions
               Recent changes                        Knowledge gaps
~~~

Illustrative data only. Make questions immediately accessible, highlight waiting work, tailor capabilities to roles, keep advanced administration out of everyday tasks, preserve evidence links and make graph exploration optional. Keep the existing global Overview distinct from individual application home. Reuse [attention](platform_core/attention.py) where appropriate. Preserve the initial application grant check and the existing inaccessible-application response. Handle disabled Knowledge, no sources, unpublished knowledge, AI off, pending imports and no access explicitly.

## 6. Ease of use

The current mental model can expose organizations, portfolios, products, applications, purposes, connectors, credentials, sources, ontology, graph generation, knowledge versions, publication, AI settings, agents and approvals before a first useful outcome. Keep the underlying controls while simplifying the path through them.

### Proposed five-stage onboarding

1. Create or select an application.
2. Choose the outcome. Offer understanding an application, investigating incidents, analysing and implementing tickets, onboarding a team or managing a portfolio.
3. Connect approved sources or upload documents.
4. Automatically process and validate knowledge. Show progress, recovery instructions and any required review or publication decision.
5. Ask a first question or investigate a sample incident.

Use [readiness.py](platform_core/readiness.py) as the source of setup state. Distinguish readiness to analyse, triage and deliver. Do not require write credentials to ask questions or analyse tickets. Keep setup resumable, avoid duplicate imports when retrying and preserve mandatory approval gates. Provide a clear next action for someone unable to configure sources.

| Proposed usability measure | Target |
|---|---:|
| First useful answer after a simple upload | Under 5 minutes |
| Basic setup with prepared credentials | Under 15 minutes |
| Open a frequently used application | At most 2 interactions |
| Start incident investigation | At most 3 interactions |
| New users completing agreed tasks without assistance | Above 90% |
| System Usability Scale score | Above 80 |

Validate with representative first-time users. Define start and end points, record task success, median duration, failures and reasons. Test keyboard navigation, focus, headings, control names, contrast, zoom, narrow screens and screen readers. Include realistic long names, large lists and loaded and empty states. The narrow-width smoke test in section 14 covers horizontal overflow only.

## 7. Critical enterprise gaps

### 7.1 P0 — Enforce source confidentiality consistently

**Observed** — [permissions.py](platform_core/permissions.py#L1) describes optional Jira authorization for AI retrieval, citations, search, chat tools, API and Code Factory selection. The stated scope deliberately leaves full source lists, detail and graph exploration visible to application members. It also describes no equivalent per-user enforcement for ServiceNow and SharePoint. This is an existing product boundary. Extending it to confidentiality across all surfaces changes behavior and needs migration planning.

**Impact** — Application membership can grant broader visibility than upstream record access. Mixed-confidentiality ingestion is a rollout blocker. The pilot restriction is to use sources all members are authorized to view.

**Implementation plan**

1. Inventory every read, derived artifact and downstream consumer. Trace [permissions](platform_core/permissions.py), [connectors](platform_core/connectors.py), [knowledge models](platform_core/models/knowledge.py), [documents](platform_core/documents.py), [originals](platform_core/originals.py), [graphs](platform_core/graphs.py), [chat](platform_core/chat_views.py), [API](platform_core/api.py), [portfolio search](platform_core/portfolio_search.py), Code Factory, ServiceOps, exports, caches, workers and benchmark contexts.
2. Define explicit sharing modes for approved application-wide data and restricted sources. Require application access first, then source access. Centralize authorization in the query or service layer before displaying content, constructing model context or generating downloadable output. Hiding a link is insufficient.
3. For restricted data, deny visibility when permissions are unknown, unmatched, expired or unresolved. Distinguish intentionally shared records from uninitialized restrictions. Preserve intentional system processing under narrowly defined, audited contexts. Check how the benchmark-only viewer is used.
4. Propagate source provenance to derived summaries, graph nodes and edges, excerpts, learned knowledge, citations, saved results and exports. Filter or regenerate mixed-source artifacts safely. Review access after revocations, including previously generated results. Ensure cache scope and invalidation reflect authorization changes.
5. Support delegated checks or verified upstream permissions where supported. Until equivalence is proven for each connector, explicitly restrict sensitive imports. Do not silently promise permission parity. Add classification policies, administrator warnings and audited changes.
6. Inventory existing data, classify legacy records, backfill permissions and provenance, validate coverage and invalidate stale projections before enabling broad access. A rollback must retain confidentiality.

**Acceptance** — Create synthetic users A and B with grants to the same application but different source rights, user C without an application grant, and a second tenant. Exercise permitted and denied cases for list, detail, graph, search, chat, citation, API, downloads, exports, derived results and model inputs. Verify authorized users keep expected functionality. Verify missing or revoked rights do not expose content, titles, snippets, relationships or sensitive counts. Repeat after a cache hit, republication, source outage and re-login. Extend [permission tests](platform_core/tests/test_permissions.py). Require zero unauthorized disclosures in this suite.

### 7.2 P0 — Make authorization refresh scalable and time-bounded

**Observed** — [sync_jira](platform_core/permissions.py#L146) checks matched accounts per issue with MAX_CHECKS = 2,000 per sync. RECHECK_HOURS = 24 selects records due for refresh. That selection interval alone cannot guarantee a revocation deadline. The reader checks stored principals. Verify stale decisions under failed or delayed syncs.

| Matched accounts | Upper bound on complete issue checks per sync |
|---:|---:|
| 10 | 200 |
| 100 | 20 |
| 500 | 4 |
| 1,000 | 2 |

The bound is floor(2,000 / matched accounts) for a fixed population and enough due issues. Above 2,000 matched accounts, the whole-issue budget check can prevent any issue progressing. These are calculations from the loop, not measured provider throughput.

**Plan** — Evaluate upstream group and bulk authorization where semantics match. Use incremental change signals and resumable bounded batches. Track per-source backlog, oldest outstanding check, unmatched accounts, errors, retries and last successful completion. Avoid publishing partial permission sets as complete. Establish an explicit freshness policy and safe behavior for expired results. Respect upstream rate limits.

**Acceptance** — Test 10, 100, 500, 1,000, 2,000 and 2,001 synthetic accounts, delayed refresh, revoked user, hidden email, transient failure, restart, repeated sync and changing membership. Demonstrate progress without starvation, safe expiry, bounded calls and measurable revocation time. Agree on a revocation deadline with the data owner before expanding access.

### 7.3 P0 — Verify enterprise data isolation

**Observed** — [tenancy.py](platform_core/tenancy.py) supports PostgreSQL row-level security and application-bound work. Administrative and queue discovery paths can operate unbound. SQLite cannot verify PostgreSQL policies. This is an assurance gap. No cross-tenant disclosure was demonstrated in the review.

**Plan** — Inventory unbound contexts and require explicit authorization for cross-application operations. Validate job pickup, binding and cleanup, connection reuse, error paths, streaming, caches, files, vector retrieval, exports and portfolio aggregation. Review [database roles](platform_core/database_roles.py), [jobs](platform_core/jobs.py), [vector index](platform_core/vector_index.py) and [database role tests](platform_core/tests/test_database_roles.py). Define tenant-specific encryption, key ownership and retention options where customer requirements justify them.

**Acceptance** — Run isolation regressions on PostgreSQL using the intended non-superuser runtime role and separate migration identity. Include two organizations with overlapping names and identifiers where possible, two applications in one organization, concurrent requests and consecutive jobs reusing resources. Confirm the intended exceptions are authorized and audited. Obtain independent security assurance before multi-customer rollout.

### 7.4 P0 — Prove high availability and recovery

**Observed** — [base deployment](docker-compose.yaml) and [scale overlay](docker-compose.scale.yaml) support distinct migration, web, worker, sandbox and supporting services. The reviewed assets did not establish production failover or restore performance. Check infrastructure managed outside this repository before proposing replacements.

**Plan** — Establish PostgreSQL high availability and point-in-time recovery, Redis resilience, durable shared or object storage, encrypted automated backups, infrastructure redundancy, deployment rollback and recovery of interrupted processing. Include original files, metadata, knowledge versions, required keys and recoverable index state. Document the owner, prerequisites, recovery sequence and consistency checks.

**Acceptance** — Restore an isolated environment from backup. Verify application access, source integrity, current publication, retrieval and queued work. Simulate component loss and worker interruption in staging. Confirm retry safety, no duplicate external action and successful rollback. Record actual elapsed time and recovered data point.

| Proposed initial objective | Target |
|---|---:|
| Availability | 99.9% |
| Recovery time objective | 60 minutes |
| Recovery point objective | 15 minutes |
| Backup restore exercise | Quarterly |
| Disaster recovery exercise | At least twice annually |

## 8. AI and knowledge intelligence

**Observed** — The committed [baseline](benchmarks/baseline.json) dated 2 December 2026 at commit 094852d contains 42 sources and 16 questions. Correct source found in 15/16 (93.75%). Correct source in the top three in 12/16 (75%). These are historical retrieval results for this specific corpus, not a fresh run, answer correctness measurement or assessment of all available benchmark packs.

| Work item | Proposed action | Priority |
|---|---|---|
| Answer accuracy | Build domain-specific evaluation sets with independently reviewed expected answers | P0 |
| Unsupported answers | Include unanswerable and ambiguous questions and assess appropriate abstention | P0 |
| Citation accuracy | Evaluate whether cited passages support each material claim | P0 |
| Freshness | Show source age, last sync, publication state and stale evidence | P0 |
| Conflicts | Detect and surface contradictory sources with dates and ownership | P1 |
| Confidence | Explain evidence strength and uncertainty without arbitrary confidence percentages | P1 |
| Completeness | Identify missing critical application knowledge | P1 |
| Feedback | Convert corrections into reviewed knowledge improvements | P1 |
| Agent evaluation | Measure successful outcomes, overrides and human corrections | P1 |
| AI cost | Report cost by application, investigation and successful outcome | P1 |

**Proposed expansion gates** — At least 500 representative questions across several applications, at least 95% citation support accuracy, at least 90% correct retrieval within the top three and zero unauthorized disclosures in the access suite. Separately evaluate knowledge answers, code analysis and incident triage. Add regressions for model, prompt and retrieval changes.

**Implementation** — Inspect [scorecard](platform_core/scorecard.py), [benchmark](platform_core/benchmark.py), [graph quality](platform_core/graph_quality.py), [agent measurements](platform_core/agent_measurements.py) and the benchmark packs first. Keep a held-out set with expected evidence, user role, acceptable answers, freshness and abstention labels. Specify denominators, report per-domain results and failure examples, and version the dataset and model configuration. Distinguish deterministic retrieval checks from live-model evaluation. Keep the original baseline for comparison.

### Recommended differentiator — Application Knowledge Health Score

Identify missing documentation for critical components, outdated runbooks, incidents without reviewed resolutions, repositories changed since publication and reliance on individual experts. Show completeness by category, owner, update date, evidence and next action. Start with transparent measures and explicit unknown states. Avoid a misleading aggregate when source coverage is unknown. Ensure each score respects the viewer's permissions.

## 9. Enterprise scalability

**Assessment** — The architecture supports incremental scaling. Production capacity is unproven. Existing work includes multiple web replicas, PostgreSQL, vector indexing, Redis coordination, separate workers and sandbox, graph monitoring, stream load tests, partitioning support, service objectives and budgets.

| Engineering review threshold | Value |
|---|---:|
| Graph relationships | 1 million |
| In-memory vectors | 200,000 |
| Indexed vectors | 5 million |
| Graph query latency | 200 ms |
| Retrieval depth | 2 hops |

Source — [graph_scale.py](platform_core/graph_scale.py#L42). These thresholds trigger architecture review. They are not capacity guarantees.

| Component | Risk to investigate | Improvement to evaluate |
|---|---|---|
| Dashboard | Work grows with application count | Batch queries, paginate and cache permission-scoped summaries |
| Authorization | User-by-record combinations multiply | Incremental and group-based processing |
| Ingestion | OCR and conversion consume CPU and memory | Independently scalable workers |
| Graph | Full rebuild costs | Incremental processing with correctness comparison |
| Vector retrieval | Index size and filters affect latency | Test representative corpora and grant selectivity |
| AI providers | Quotas, latency and cost | Rate controls, routing, backpressure and budgets |
| File storage | Shared runtime volume creates deployment dependencies | Durable object storage abstraction where justified |
| Jobs | Large tenants affect smaller workloads | Fair scheduling, limits and queue visibility |
| Database | Connection, reporting and transaction pressure | Pooling and measured read scaling |

[Dashboard](platform_core/views.py#L360) materializes accessible applications. [Attention](platform_core/attention.py#L244) evaluates knowledge, screening and setup work per application. Profile query count and latency at 1, 10, 100 and 500 grants for owners and viewers. Record before and after results. Preserve attention ordering, totals, role filters and feature gates. Prevent a constant number of visible cards from masking expensive work across the entire portfolio.

### Proposed validation stages

| Stage | Registered users | Applications | Concurrent users | Decision |
|---|---:|---:|---:|---|
| Pilot | 25–100 | 3–10 | 10–25 | Start here |
| Department | 100–500 | 10–50 | 50–100 | Validate first |
| Business unit | 500–2,000 | 50–200 | 100–300 | Performance engineering |
| Enterprise | 2,000–10,000 | 200–1,000 | 300–1,000 | High availability and capacity validation |
| Large enterprise | 10,000+ | 1,000+ | 1,000+ | Dedicated scale programme |

These are proposed test stages only. Size actual capacity by active streams, document volume, repository size, sync frequency, provider limits and infrastructure. Record fixture sizes, workload mix, concurrency, host resources and duration. Measure p50/p95/p99 response times, time to first token, completion time, errors, throughput, queue age, connection usage, CPU, memory, cost and tenant fairness. Include bursts, sustained load and recovery. [Stream tests](platform_core/load_streams.py) use a simulated model. Combine with ingestion, search, chat and incidents. Review [SLOs](platform_core/slo.py) and [metrics](platform_core/metrics.py) before defining gates. A window with too few events is insufficient proof.

### Recommended target deployment

~~~text
Enterprise identity (SSO / SCIM / MFA)
                 ↓
          Load balancer
                 ↓
       Replicated web / API
                 ↓
       Workload coordination (Redis and database-backed jobs)
                 ↓
 Ingestion | Knowledge | AI workers | Isolated execution
                 ↓
 PostgreSQL HA + pgvector | Object storage | AI gateway / providers
                 ↓
          Monitoring, audit and recovery
~~~

This is a proposed logical layout. Preserve current database-backed job semantics unless measurements justify changes. Scale the bottleneck identified by profiling.

## 10. Product opportunities

Some capabilities already have foundations. Inspect existing workflows before building new ones.

| Capability | Value and acceptance example | Priority |
|---|---|---|
| Role-based application home | Relevant tasks and permitted actions by role | P0 |
| Guided onboarding | A useful first outcome with minimal configuration | P0 |
| Application knowledge health | Measurable coverage and missing knowledge with next steps | P1 |
| Portfolio dashboard | Aggregate authorized applications and drill into evidence | P1 |
| Cross-application impact analysis | Identify affected consumers and evidence for a proposed change | P1 |
| Dependency visualization | Explore relationships across permitted applications | P1 |
| SME and ownership mapping | Identify single-person dependencies and missing ownership | P1 |
| Incident recurrence | Group similar failures, link previous resolutions and allow correction | P1 |
| Knowledge gap recommendations | Turn gaps into prioritized, assignable review tasks | P1 |
| Business value analytics | Compare outcomes with a documented baseline and attributable cost | P1 |
| Transition assessment | Identify missing handover material, owners and unresolved risks | P2 |
| Modernization readiness | Present dependencies, change history and migration risks | P2 |
| Teams and Slack | Bring authorized answers and deep links into everyday workflows | P2 |
| Additional connectors | Expand coverage with verified authorization, sync and deletion | P2 |

Leadership needs operational risk, coverage, estimated engineering hours saved, repeat incidents, transition readiness, mean time to resolution, AI spending versus benefits, onboarding time and portfolio change exposure. Define date ranges and sample sizes. Label estimates, avoid double counting savings and respect permissions in aggregates and drill-down.

## 11. Proposed 16-week roadmap

Indicative schedule dependent on team capacity, infrastructure and customer participation. Workstreams overlap. Completion depends on evidence.

### Phase 1 · Weeks 1–4 · P0 · Trust and foundations

- [ ] Engineering and security — consistent source authorization, permission refresh and tenant isolation validation.
- [ ] Data governance — classification, retention, provider data controls and pilot source restrictions.
- [ ] AI evaluation — expand test data and establish baseline quality by workflow.
- [ ] Operations — verify backup and restore, document evidence.
- [ ] Product and engineering — record current usability, latency and costs.

**Exit** — Approved restricted pilot, verified access boundaries and successful recovery exercise. Keep mixed-confidentiality sources out until sections 7.1 and 7.2 pass.

### Phase 2 · Weeks 3–7 · P0/P1 · User experience and adoption

- [ ] Build role-based application home, simplified navigation, favorites and application search.
- [ ] Deliver five-stage guided onboarding with consistent progress and resumable setup.
- [ ] Consolidate typography, spacing, components and brand fallback.
- [ ] Improve chat evidence, freshness and uncertainty indicators.
- [ ] Validate keyboard, contrast, screen reader, zoom and responsive behavior.
- [ ] Provide an isolated sample application with synthetic knowledge and incidents.

**Exit** — At least 90% of representative participants complete agreed tasks without assistance. Record results for section 6 targets.

### Phase 3 · Weeks 5–10 · P0/P1 · Scale and reliability

- [ ] Validate high availability and durable storage.
- [ ] Profile and optimize dashboard and database access.
- [ ] Establish independent worker scaling and scheduling fairness.
- [ ] Run mixed ingestion, search, chat and incident workloads.
- [ ] Add operational dashboards and actionable alerts where missing.
- [ ] Exercise failover, recovery, deployment rollback and interrupted processing.

**Exit** — Sustain twice the expected pilot peak against agreed latency and reliability objectives. Record duration and measurements. Pass recovery and integrity checks.

### Phase 4 · Weeks 8–13 · P1 · Intelligence and business value

- [ ] Deliver application knowledge health, gaps and stale information detection.
- [ ] Validate incident recurrence analysis against reviewed historical cases.
- [ ] Add authorized dependency and architecture impact analysis.
- [ ] Deliver portfolio executive reporting and AI cost versus outcome measures.

**Exit** — Demonstrate improvement in selected engineering and support outcomes against comparable baseline cases.

### Phase 5 · Weeks 12–16 · P0 · Pilot and readiness decision

- [ ] Obtain independent security assessment and data privacy and governance review.
- [ ] Rehearse production deployment and rollback.
- [ ] Run a controlled internal or customer pilot and user acceptance tests.
- [ ] Obtain performance and resilience evidence.
- [ ] Assign support ownership and complete operational handover.
- [ ] Record production go/no-go, risks, owners, exceptions and review dates.

**Exit** — Formal readiness approval against measurable criteria. This internal review does not confer external certification.

## 12. Pilot strategy

Select three distinct applications. A legacy application tests knowledge extraction and onboarding. A frequently changing application tests Code Factory and change analysis. An incident-heavy application tests ServiceOps and historical resolution intelligence.

**Suggested pilot** — 3–5 applications, 30–50 users, developers, support engineers, SMEs and owners, approved historical tickets and incidents, approved repositories and documents, four to six weeks of measured usage. Section 9 ranges are for performance validation.

| Business outcome | Proposed target |
|---|---:|
| Application onboarding time | 30% reduction |
| Information search time | 50% reduction |
| Incident investigation time | 30% reduction |
| Ticket analysis effort | 25% reduction |
| Repeated SME queries | 30% reduction |
| Weekly active pilot users | Above 70% |
| User satisfaction | Above 4/5 |
| Unauthorized information disclosure | Zero |

Record baseline times, populations and comparable tasks before rollout. Compare similar incident severity and ticket complexity. Define weekly activity as a meaningful task, report participant counts and collect qualitative failure reasons. Stop expansion and investigate any unauthorized exposure. These are objectives, not demonstrated benefits.

## 13. Avoid premature expansion

- Adding agents without measuring current effectiveness.
- Rewriting into microservices without measured need.
- Introducing a dedicated graph database without evidence of storage or retrieval pressure.
- Expanding connectors before resolving permission consistency.
- Adding configuration screens where guided defaults suffice.
- Enabling broad autonomous production changes.
- Claiming enterprise capacity without representative load tests.
- Expanding to unrelated domains before proving engineering and operations value.

## 14. Review verification and limitations

| Activity | Result in original review |
|---|---|
| Source, architecture and deployment inspection | Completed for reviewed areas without consulting the documentation folder |
| Browser inspection | Signed-in owner, test data, seven captures |
| Django system checks | Passed |
| Targeted tests | 139 passed on final run, including a temporary capture and width check |
| Narrow-screen smoke check | No horizontal page overflow in seven inspected screens at 390 CSS px viewport |
| Production PostgreSQL / Redis load test | Not run |
| Live enterprise connectors and model accuracy | Not tested |
| Independent security assessment | Not performed |
| Production disaster recovery simulation | Not performed |

The review used local SQLite. Two initial errors from missing static manifest entries were resolved by collectstatic. The temporary capture method was added in memory to PagesTests and is not a committed test, so reruns may show a different count. The owner used a prepared session. Sign-in, populated dashboards, full mobile usability and production infrastructure still require validation. The review generated static assets and screenshots. No application source code was modified.

### Reproduce the core checks locally

From the repository root in PowerShell, use an isolated development environment with Chrome and Playwright. Verify test settings first. The collection step writes generated static assets.

~~~powershell
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py collectstatic --noinput
$env:DIGITAL_BRAIN_REQUIRE_BROWSER = '1'
$reviewTests = @(
  'platform_core.tests.test_browser.PagesTests'
  'platform_core.tests.test_permissions'
  'platform_core.tests.test_scim'
  'platform_core.tests.test_sso'
  'platform_core.tests.test_budget'
  'platform_core.tests.test_retention'
  'platform_core.tests.test_masking'
  'platform_core.tests.test_slo'
  'platform_core.tests.test_graph_scale'
  'platform_core.tests.test_load_streams'
)
.\.venv\Scripts\python.exe manage.py test @reviewTests
~~~

For additional captures use the signed-in fixture in [test_browser.py](platform_core/tests/test_browser.py). Open dashboard without an app ID, then application, onboarding, chat, serviceops, graph and documents with the fixture application ID. Capture at 1280 × 720, resize to 390 × 844, compare document scroll width with viewport width and restore desktop size between screens. Check image completion and natural width separately. Add durable assertions for confirmed issues. Run the wider browser suite and [CI checks](.github/workflows/ci.yml) before merging, including PostgreSQL coverage. The review run was a subset of CI.

## 15. Final recommendation

Continue investing. Digital Brain is a technically advanced pilot candidate with a credible path to enterprise production.

1. **Trust** — every user sees only authorized information.
2. **Simplicity** — first useful outcome within minutes.
3. **Accuracy** — answers and recommendations verified against representative enterprise data.
4. **Scale** — predictable performance, availability and recovery.
5. **Business value** — measured productivity, operational savings and knowledge retention.

The next milestone is an independently evaluated enterprise pilot demonstrating faster application understanding, engineering delivery and incident resolution.

## 16. Suggested first implementation sequence for Claude

| Order | Change | Completion evidence |
|---|---|---|
| 1 | Map existing authorization by connector, role and surface | Matrix of current behavior, intended behavior, regression test and owner |
| 2 | Build restricted-source fixtures and enforce section 7.1 centrally | Positive and negative tests, legacy migration plan and proof that unauthorized content stays out of model inputs |
| 3 | Close stale permission and sync progress gaps | Revocation, interruption, backlog, quota and large-membership results |
| 4 | Validate PostgreSQL isolation and recovery with platform owners | Runtime-role and worker tests, restore and failover evidence or explicit unresolved dependencies |
| 5 | Fix confirmed UI inconsistencies and establish usability baselines | Desktop and narrow captures, progress and branding tests, user task results |
| 6 | Deliver access-aware home and purpose-based setup | Role, feature, empty-state, deep-link and approval tests |
| 7 | Expand evaluation and profile realistic workloads | Versioned AI and performance results with measured bottlenecks and remaining risks |
| 8 | Introduce health, portfolio and ROI features after permission and evidence gates | Approved metrics and pilot outcome comparison |

Distinguish completed code from deployment configuration, external assurance and customer decisions. If a proposed fix already exists, verify it and record the evidence. Keep the original review as the baseline and report subsequent implementation status separately.

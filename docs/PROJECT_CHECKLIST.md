# Aicaller — Exhaustive Project Checklist

## Rule

**Nothing is skipped.** Every phase, step and sub-step must be explicitly marked COMPLETE only after implementation and verification. If a dependency prevents completion, mark it BLOCKED and record the reason; do not silently bypass it.

## Phase 0 — Architecture Freeze

### 0.1 Repository audit
- [x] Confirm repository identity and visibility
- [x] Confirm default branch
- [x] Confirm current repository size/state
- [x] Confirm whether existing source code exists
- [x] Record existing application structure — empty baseline
- [x] Record existing build system — none existed
- [x] Record existing backend/frontend components — none existed
- [x] Record existing API integrations — none existed
- [x] Record existing database/storage integrations — none existed
- [x] Record existing authentication — none existed
- [x] Record existing permissions — none existed
- [x] Record existing CI/CD — none existed
- [x] Record existing tests — none existed
- [x] Record existing issues/PRs
- [x] Freeze baseline before implementation

### 0.2 Architecture decisions
- [x] Telephony provider decision — Exotel AgentStream initial India-first adapter; alternatives retained
- [x] Call-routing model decision — deterministic call-state machine with policy-driven routing
- [x] Media transport decision — provider media adapter with WSS/SIP/WebRTC boundary
- [x] Media-server/framework decision — LiveKit Agents primary; Pipecat fallback
- [x] STT decision — modular STT interface; realtime-model path primary initially
- [x] LLM decision — OpenAI Realtime adapter initially; provider abstraction retained
- [x] TTS decision — realtime model initially; explicit TTS interface retained for cascaded fallback
- [x] VAD decision — realtime turn detection/VAD initially; standalone VAD remains replaceable
- [x] Audio processing decision — normalized internal audio, jitter buffer, VAD, interruption, packet-loss handling, noise/gain processing where appropriate
- [x] Backend/runtime decision — Python + FastAPI + worker service
- [x] Database decision — PostgreSQL
- [x] Audio object-storage decision — S3-compatible encrypted object storage
- [x] Authentication/authorization decision — short-lived tokens + server-side authorization
- [x] Notification decision — FCM primary; optional adapters later
- [x] Calendar/CRM integration strategy — adapter-based, confirmation required for external actions
- [x] Observability strategy — structured logs, metrics, traces, error tracking, call correlation IDs
- [x] Security/privacy baseline — TLS/WSS, secret isolation, access control, encryption, retention, prompt-injection and sensitive-data controls
- [x] Failure/fallback strategy — bounded retry, human/voicemail fallback, safe termination
- [x] Cost-control strategy — per-call duration/model/recording budgets plus daily/monthly limits
- [x] Testing strategy — unit, integration, E2E, resilience, security and performance gates

### 0.3 Call-state model
- [x] Define every call state
- [x] Define every valid state transition
- [x] Define transition triggers
- [x] Define timeout for every applicable state
- [x] Define failure transition for every applicable state
- [x] Define human takeover transition
- [x] Define call termination transition
- [x] Define post-call transition

### 0.4 Baseline verification
- [x] Architecture reviewed
- [x] Dependencies identified
- [x] No unresolved critical architectural contradiction
- [x] Phase 0 completion audit performed

## Phase 1 — Telephony Foundation
- [ ] Virtual/DID number
- [x] Incoming webhook — endpoint and adapter boundary implemented; provider authentication remains blocked until account credentials/mechanism are configured
- [x] Caller metadata handling — adapter parses caller number
- [x] Call ID correlation — provider call ID is retained in domain session
- [ ] Human ringing path — provider-neutral action boundary implemented; actual Exotel human bridge/transfer remains blocked pending account-specific flow configuration and runtime verification
- [x] AI timeout path — deterministic timeout evaluation and failure transition implemented and covered by CI-verified tests; live worker/provider execution remains pending
- [x] Conditional routing — policy-driven initial human/AI target selection implemented and covered by CI-verified tests
- [x] Call-state persistence boundary — repository interface plus PostgreSQL model/repository and Alembic migration implemented; live DB verification remains pending
- [x] Telephony error handling — invalid/missing IDs and invalid transitions are rejected; provider-specific failure handling remains pending
- [x] Phase 1 tests — unit/security tests added; real-provider and live-PostgreSQL tests pending
- [ ] Phase 1 completion audit

## Phase 2 — Real-Time Audio Engine
- [ ] Media connection — Exotel AgentStream WSS endpoint and authenticated stream boundary implemented; real provider connection still requires account/configuration and runtime verification
- [ ] Streaming transport — WebSocket receive path implemented for text/binary AgentStream frames; real media streaming verification pending
- [x] Jitter buffering — bounded sequence-aware buffer implemented; gap recovery policy remains separate
- [x] AEC — deterministic mono PCM16 NLMS canceller implemented, explicitly aligned reference-buffer integration wired into the inbound path, and CI-covered format/echo/error tests; real acoustic/provider runtime verification remains pending
- [x] Noise suppression — deterministic stationary-noise suppression integrated after AEC and covered by CI-targeted format, adaptation, metadata, and silence tests; real acoustic/provider runtime verification remains pending
- [x] AGC where appropriate — bounded PCM16 mono frame-level gain control is integrated after noise suppression and before VAD, with gain-bound, attenuation-bound, metadata, and malformed-format tests; real acoustic/provider runtime verification remains pending
- [x] VAD — deterministic PCM16 mono energy VAD with configurable speech/silence hysteresis and CI-covered transition/format tests; runtime/provider calibration remains pending
- [x] Packet-loss handling — bounded gap policy, explicit silence-frame primitive, and jitter-pipeline integration implemented and covered by CI-verified tests; real-media runtime verification remains pending
- [x] Audio buffering — bounded inbound pipeline now buffers, orders, and releases audio frames
- [x] Audio codec conversion — tested mono PCM16LE 8 kHz ↔ G.711 μ-law conversion for the OpenAI telephony path; provider runtime validation remains pending
- [x] Input pipeline — provider-neutral inbound frame path implemented before codec/VAD/AI processing
- [x] Output pipeline — bounded, sequence-aware provider-neutral outbound audio queue implemented; provider-specific media encoding/sending and real-call verification remain pending
- [ ] Phase 2 tests — parser and WebSocket tests added; runtime execution and real-call verification pending
- [ ] Phase 2 completion audit

## Phase 3 — AI Voice Brain
- [ ] Streaming STT
- [ ] Partial transcript
- [ ] Final transcript
- [ ] Language handling
- [ ] Conversation manager
- [ ] Intent context
- [ ] Policy context
- [ ] LLM streaming
- [ ] Streaming TTS
- [ ] Response validation
- [ ] AI disclosure
- [ ] Phase 3 tests
- [ ] Phase 3 completion audit

## Phase 4 — Barge-in
- [x] Speech detection during TTS — consecutive-speech/confidence gate implemented and CI-tested; real VAD tuning on provider audio pending
- [x] TTS cancellation — idempotent cancellation signal implemented and CI-tested; actual provider stream cancellation wiring remains runtime-dependent
- [x] Audio-buffer flush — pending outbound TTS frames discarded and sequence cursor reset; CI-tested
- [x] Caller speech capture — bounded normalized PCM frames captured with stream/timing validation; CI-tested
- [x] Context preservation — interrupted utterance and TTS generation retained in a single-use context store; CI-tested
- [x] Repeated interruption handling — generation tracking and interruption cap implemented; rejected over-limit events no longer mutate controller state; CI-tested in workflow #127
- [x] Barge-in latency measurement — ordered detection/cancellation/flush timestamps and duration calculation implemented; deterministic tests pass; production latency measurement pending
- [x] Phase 4 tests — component-chain integration test plus focused tests passed in workflow #127 on commit `bb1d2d8dc26cec5b1b16bcc27532a56c8b839d2e`; subsequent audit/checklist documentation is still running through CI
- [ ] Phase 4 completion audit — audit document created; final documentation workflow and real provider runtime gate remain pending

## Phase 5 — Intent & Routing
- [x] Caller classification — deterministic English/Hindi phrase classifier implemented; broader language coverage and production ML calibration remain pending
- [x] Intent classification — urgent, human request, spam, important, routine, and unknown intents are represented
- [x] Confidence scores — deterministic rule-derived confidence/indicator scores recorded; not calibrated probabilities
- [x] Spam scoring — spam indicators scored; automatic blocking remains opt-in and disabled by default
- [x] Urgency scoring — urgency indicators scored, direct negation checked, and escalation precedence tested
- [x] Configurable thresholds — urgent, spam, important, human-request and routing escalation thresholds validated; class labels cannot bypass score thresholds
- [x] Routing rules — live AgentStream completed utterances now hand off to OpenAI Realtime transcription, then final transcript → classifier/router → coordinator; CI-tested with a mocked transport
- [x] Rule precedence — urgency and explicit human request outrank spam; threshold and precedence regressions tested
- [x] Human escalation — provider action must succeed before state transition; Exotel ring/takeover remains fail-closed pending account-specific bridge implementation
- [x] Phase 5 tests — workflow #214 passed on commit `7cf803ed1a30be13a72df5cbe10ff860fa310ea4`; 240 passed, Ruff clean. Includes route-level final urgent transcript → coordinator → provider action, provider-error fail-closed, duplicate-takeover, and expanded Hindi/English classification regressions
- [x] Provider validation runbook — `docs/PHASE_5_PROVIDER_VALIDATION.md` documents reproducible OpenAI handshake and live AgentStream/Exotel validation steps; documentation only, not runtime sign-off
- [ ] Phase 5 completion audit — real OpenAI handshake, live Exotel AgentStream call, account-specific human ring/bridge action, real-call audio/latency validation, and final regression audit remain pending

## Phase 6 — Human Takeover
- [x] Takeover request — `HumanTakeoverController.request_takeover` transitions `AI_CALL -> TAKEOVER_REQUESTED`, fails closed when unconfigured, and is idempotent; local tests pass (pending push/CI)
- [x] AI speech stop — idempotent `TTSCancellationController.cancel(reason="human_takeover")` invoked on bridge confirmation and disconnect; provider stream stop remains runtime-dependent
- [x] AI input/output mute logic — `AIMuteState(input_muted=True, output_muted=True)` enforced on confirmation, disconnect, and active-leg failure; live audio-path gating pending
- [ ] Human bridge — `HumanBridgeAdapter` protocol defined; Exotel live bridge/transfer remains blocked pending account-specific flow configuration and runtime verification
- [x] Caller continuity — `TakeoverContinuitySnapshot` tracks `caller_connected` across takeover lifecycle; live-call continuity pending
- [x] Transcript continuity — `TakeoverContinuitySnapshot` preserves `TranscriptState` sequence and text across takeover; live-call continuity pending
- [x] Recording continuity — `TakeoverContinuitySnapshot` preserves `recording_active` flag across takeover; recording pipeline itself (Phase 12) pending
- [x] Takeover timeout — centralized `TimeoutBudgets.takeover_bridge_seconds` (3.0 s default) enforced by `evaluate_timeout`; live-call measurement pending
- [x] Takeover failure fallback — restores `AI_CALL` when no human leg is active, or mutes/flushes and transitions to `FAILURE` when a human leg is active
- [x] Phase 6 tests — `tests/test_human_takeover.py` and `tests/test_timeout_budgets.py` pass locally (284 total passed, Ruff clean; pending push/CI)
- [ ] Phase 6 completion audit — `docs/PHASE_6_PROGRESS_AUDIT.md` created; push/CI and live Exotel bridge gate remain pending

## Phase 7 — Whisper / Coach
- [x] Listen-only mode — `WhisperCoachSession.enter_listen_only` forwards caller audio while keeping human mic muted and blocking unmute/suggestions; local tests pass (pending push/CI)
- [x] Private coach channel — `CoachChannelMessage` enforces `audience="human_only"` and `route_coach_to_caller` always raises `WhisperCoachPrivacyError`; live audio mixing pending
- [x] Human-to-caller mute state — `set_human_to_caller_mute` keeps mic muted by default and restricts unmute to `WHISPER` mode in `HUMAN_CALL` state
- [x] Caller-to-human audio — `route_caller_audio` validates `stream_sid` match and forwards frames only when coaching is active; live telephony transport pending
- [x] AI suggestions — `push_suggestion` validates via `ResponseValidator`, redacts sensitive digit runs, and bounds history; live LLM coaching prompt wiring pending
- [x] Privacy controls — `CoachPrivacyPolicy` forbids coach-to-caller routing, redacts sensitive digits, emits sanitized events, and clears suggestions on stop unless retention is opted in
- [x] Phase 7 tests — `tests/test_whisper_coach.py` passes locally (291 total passed, Ruff clean; pending push/CI)
- [ ] Phase 7 completion audit — `docs/PHASE_7_PROGRESS_AUDIT.md` created; push/CI and live telephony isolation verification remain pending

## Phase 8 — Live Dashboard
- [x] Active call screen — `GET /dashboard` serves the operator console backed by `LiveCallRegistry` and `WS /api/dashboard/ws`; auth (Phase 11) and live browser check pending
- [x] Caller identity — displays caller label, phone number, call ID, state, and stream ID from `ActiveCallView`
- [x] Live transcript — bounded partial/final transcript stream in `LiveCallRegistry` and console UI; raw live transcript retention forwarding awaits Phase 11/12 policy alignment
- [x] Intent/urgency/spam indicators — intent, routing action, urgency, spam, and human-request meters synced from `consume_realtime_events`
- [x] Takeover control — `POST /api/dashboard/calls/{call_id}/takeover` wired and intentionally fails closed (`503`) until Exotel bridge is configured
- [x] Whisper control — `POST /api/dashboard/calls/{call_id}/whisper` enforces Phase 7 `Off`/`Listen`/`Whisper` modes and mic-mute gating
- [x] End-call control — `POST /api/dashboard/calls/{call_id}/end` transitions calls to `CALL_ENDED`, stops coaching, and disconnects status
- [x] Connection status — top-bar live WebSocket status chip (`Live`/`Connecting…`/`Disconnected`) with auto-reconnect and `/api/ready` summary
- [x] Error state UI — dismissible alert banner wired to WS parse errors, API `409`/`503` failures, and backend `last_error` call state
- [x] Phase 8 tests — `tests/test_live_dashboard.py` passes locally (298 total passed, Ruff clean; pending push/CI)
- [ ] Phase 8 completion audit — `docs/PHASE_8_PROGRESS_AUDIT.md` created; push/CI, dashboard auth (Phase 11), and live browser/provider verification remain pending

## Phase 9 — Identity & Memory
- [x] Contact resolution — `normalize_phone_number` (India `+91` / E.164) and `CallerIdentityResolver` implemented and locally tested (pending push/CI)
- [x] Local contact privacy boundary — `LocalContactBook.export_external` blocks unapproved exports unless `allow_external_export=True`; DB encryption/audit pending Phase 11
- [x] Known/unknown classification — `CallerIdentityStatus` classifies `KNOWN`, `UNKNOWN`, and `ANONYMOUS` callers deterministically
- [x] Short-term conversation memory — `ShortTermMemoryStore` provides bounded per-call key/value memory
- [x] Memory expiry — automatic TTL pruning on read/write plus `purge_expired()` and `clear_call()`
- [x] Caller history — `CallerHistoryStore` retains bounded newest-first caller records with retention pruning and `delete_caller()`
- [x] Previous intent — `CallerHistoryStore.previous_intent()` and `ResolvedCaller.previous_intent` expose the latest prior `CallIntent`
- [x] Previous interaction metadata — `CallerInteractionMetadata` records call ID, intent, outcome, timestamp, duration, and optional summary
- [x] Phase 9 tests — `tests/test_identity_memory.py` passes locally (304 total passed, Ruff clean; pending push/CI)
- [ ] Phase 9 completion audit — `docs/PHASE_9_PROGRESS_AUDIT.md` created; push/CI, PostgreSQL persistence, and live call wiring remain pending

## Phase 10 — IVR / Spam / Voicemail
- [x] Human detection — `AutomatedCallerDetector` returns `CallerKind.HUMAN` when speech has no automated markers; live audio evaluation pending
- [x] IVR detection — Hindi/English IVR menu phrases, `press`/`dial` patterns, and DTMF signals classified deterministically (pending push/CI)
- [x] DTMF detection — `DTMFTracker` validates and records `0-9`/`*`/`#`/`A-D` per AgentStream call; invalid digits close with code `1003`; outbound DTMF sending pending
- [x] Voicemail detection — Hindi/English voicemail prompt phrases classified deterministically with configurable threshold; live beep/audio detection pending
- [x] Automated caller handling — `AutomatedCallerDetector` reuses `CallerClassifier` spam scoring while preserving urgency/human-request precedence
- [x] Configurable actions — `AutomatedCallerPolicy` maps each `CallerKind` to an `AutomatedCallerAction` with non-destructive defaults
- [x] Phase 10 tests — `tests/test_automated_caller.py` passes locally (317 total passed, Ruff clean; pending push/CI)
- [ ] Phase 10 completion audit — `docs/PHASE_10_PROGRESS_AUDIT.md` created; push/CI and live telephony verification remain pending

## Phase 11 — Security & Privacy
- [x] TLS/HTTPS — `require_https_url` enforces HTTPS with explicit localhost opt-in; production TLS termination pending deployment
- [x] Secure WebSocket — `require_wss_url` enforces WSS with explicit localhost opt-in; production WSS deployment pending
- [x] Authentication — `SessionTokenService` issues/verifies short-lived HMAC-SHA256 bearer tokens; enforced on dashboard API/WS when secret set or `app_env=production`
- [x] Authorization — `Role` (`VIEWER`, `OPERATOR`, `ADMIN`) permission matrix enforced on dashboard REST/WS endpoints (`401`/`403`/WS `1008`)
- [x] Session/device controls — `jti` token revocation and `device_id` revocation enforced; persistent revocation store (Redis) pending deployment
- [x] Secret management — `SecretBox` prevents repr/str leaks and `redact_secrets` strips headers/keys/query secrets; external secret manager pending deployment
- [x] API-key isolation — server-side `SecretBox` and `redact_secrets` plus fail-closed smoke/readiness endpoints never expose keys
- [ ] Encryption at rest — `AtRestCipher` protocol and `FailClosedCipher` implemented; KMS/envelope cipher adapter pending deployment
- [x] Secure audio URLs — `SignedAudioURLService` issues/verifies short-lived HMAC-signed HTTPS URLs bound to `recording_id`
- [x] Prompt-injection defenses — `PromptInjectionGuard` detects English/Hindi override attempts and wraps caller text as untrusted `<caller_transcript>`
- [x] Sensitive-data policy — `SensitiveDataPolicy` redacts card/Aadhaar/PAN/OTP/CVV/PIN disclosures and flags disallowed credential-collection requests
- [x] Data retention controls — versioned `RetentionPolicy` computes category cutoffs and expiry across audio, transcripts, and metadata
- [x] Phase 11 security tests — `tests/test_security_privacy.py` passes locally (326 total passed, Ruff clean; pending push/CI)
- [ ] Phase 11 completion audit — `docs/PHASE_11_PROGRESS_AUDIT.md` created; push/CI, KMS encryption, and deployment TLS verification remain pending

## Phase 12 — Recording & Transcript
- [x] Recording pipeline — consent-gated bounded `RecordingPipeline` with SHA-256 integrity and post-finalize buffer clearing (pending push/CI)
- [ ] Encrypted object storage — `ObjectStorageBackend` protocol and `EncryptedObjectStorage` (fail-closed default cipher) implemented; S3/KMS adapter pending deployment
- [x] Transcript storage — `RecordingTranscriptService.save_transcript` enforces monotonic sequence and redacts sensitive disclosures via `SensitiveDataPolicy`
- [x] Call metadata — `CallRecordMetadata` captures call direction, timestamps, duration, final state, intent, outcome, and artifact links
- [x] Recording retention — `RetentionPolicy` audio expiry enforced on reads and purged from storage via `purge_expired`
- [x] Transcript retention — `RetentionPolicy` transcript/metadata expiry enforced on reads and purged via `purge_expired` / `delete_call_artifacts`
- [x] Retrieval permissions — RBAC enforces `recordings:read` for audio, `calls:read` for transcripts/metadata, and `admin:retention` for purge/deletion
- [x] Phase 12 tests — `tests/test_recording_transcript.py` passes locally (330 total passed, Ruff clean; pending push/CI)
- [ ] Phase 12 completion audit — `docs/PHASE_12_PROGRESS_AUDIT.md` created; push/CI, S3/KMS adapter, and DB persistence remain pending

## Phase 13 — Post-call AI
- [x] Transcript finalization — `finalize_transcript` / `finalize_stored_transcript` enforce monotonic order, strip blanks, redact sensitive disclosures, and flag injection (pending push/CI)
- [x] Summary — deterministic redacted summary generated in `PostCallAnalyzer._build_summary`; live LLM summarization pending
- [x] Intent — reuses `CallerClassifier` to populate `PostCallAnalysis.intent`
- [x] Urgency — computes `urgency_score` and `is_urgent` against configured classifier thresholds
- [x] Action extraction — extracts `CALLBACK`, `SCHEDULE_MEETING`, `SEND_DETAILS`, `ESCALATE_HUMAN`, and `BLOCK_REVIEW` with `requires_confirmation=True`
- [x] Structured output validation — strict frozen Pydantic `PostCallAnalysis` / `ExtractedAction` (`extra="forbid"`) enforced on deterministic and LLM outputs
- [x] Phase 13 tests — `tests/test_post_call_ai.py` passes locally (335 total passed, Ruff clean; pending push/CI)
- [ ] Phase 13 completion audit — `docs/PHASE_13_PROGRESS_AUDIT.md` created; push/CI and live LLM evaluation remain pending

## Phase 14 — Notifications
- [x] Android notification — `build_android_notification` builds urgency-aware channels, priority, deep link, and sanitized metadata (pending push/CI)
- [x] FCM — `build_fcm_message` builds HTTP v1 envelopes; `FCMNotificationAdapter` fails closed until Firebase credentials/transport are configured
- [x] Optional Telegram — `TelegramNotificationAdapter` boundary implemented fail-closed pending bot token and chat ID
- [x] Optional SMS — `SMSNotificationAdapter` boundary implemented fail-closed pending SMS provider credentials
- [x] Notification preferences — `NotificationPreferences` handles enabled channels, spam opt-in, quiet hours with urgent bypass, retries, and redaction
- [x] Notification failure handling — `NotificationDispatcher` enforces bounded retries, isolates failures across channels, and records only error class names
- [x] Phase 14 tests — `tests/test_notifications.py` passes locally (340 total passed, Ruff clean; pending push/CI)
- [ ] Phase 14 completion audit — `docs/PHASE_14_PROGRESS_AUDIT.md` created; push/CI and live FCM/Telegram/SMS delivery checks remain pending

## Phase 15 — Calendar / CRM
- [x] Structured action schema — strict Pydantic `CalendarEventAction` / `CRMNoteAction` (`extra="forbid"`, `requires_confirmation=True`) validated locally (pending push/CI)
- [x] User confirmation — `ExternalActionExecutor` blocks external actions without matching approved `ActionConfirmation`
- [ ] Calendar integration — `CalendarAdapter` protocol and `FailClosedCalendarAdapter` implemented; live OAuth/provider adapter pending credentials
- [ ] CRM integration — `CRMAdapter` protocol and `FailClosedCRMAdapter` implemented; live provider adapter pending credentials
- [x] Permission boundaries — enforces `calls:control` RBAC permission, target allowlist, and duplicate action suppression
- [x] Failure handling — catches provider/network errors and returns sanitized error class names without retrying unapproved side effects
- [x] Phase 15 tests — `tests/test_integrations.py` passes locally (351 total passed, Ruff clean; pending push/CI)
- [ ] Phase 15 completion audit — `docs/PHASE_15_PROGRESS_AUDIT.md` created; push/CI and live Calendar/CRM verification remain pending

## Phase 16 — Failure Recovery
- [x] STT retry — `decide_stt_failure` retries within budget then falls back to human/voicemail/safe termination (pending push/CI)
- [x] LLM retry — `decide_llm_failure` retries within budget then returns deterministic fallback phrase
- [x] TTS retry — `decide_tts_failure` retries within budget then switches to fallback voice or human/voicemail fallback
- [x] Telephony failure path — `decide_telephony_failure` routes cleanly to safe termination
- [x] Network disconnect — `decide_network_disconnect` routes to configured human/voicemail/safe termination fallback
- [x] WebSocket reconnect — `decide_ws_disconnect` enforces `TimeoutBudgets.ws_reconnect_max_attempts` with exponential backoff
- [x] Provider failure — `decide_provider_failure` applies configured fallback hierarchy
- [x] Human fallback — prioritized when `human_available=True`
- [x] Voicemail fallback — used when human is unavailable and `voicemail_available=True`
- [x] Safe termination — `safe_terminate` transitions active or failed calls to `CALL_ENDED` idempotently
- [x] Phase 16 tests — `tests/test_failure_recovery.py` passes locally (351 total passed, Ruff clean; pending push/CI)
- [ ] Phase 16 completion audit — `docs/PHASE_16_PROGRESS_AUDIT.md` created; push/CI and live chaos/reconnect verification remain pending

## Phase 17 — Observability
- [x] Call correlation IDs — `generate_correlation_id` and `CorrelationContext` link events, spans, and errors (pending push/CI)
- [x] Structured events — `TelemetryEvent.to_json()` emits compact JSON with `redact_secrets` applied to all string fields
- [x] Metrics — `MetricsRegistry` tracks labeled counters, gauges, and bounded latency percentiles (`min`/`p50`/`p95`/`max`)
- [x] Logs — redacted structured event recording in `ObservabilityRecorder.emit`
- [x] Error tracking — `ErrorTracker` protocol and bounded `InMemoryErrorTracker` capture sanitized error classes only
- [x] Latency tracing — `LatencySpan` context manager records monotonic ms durations and auto-captures exceptions
- [x] Takeover metrics — `MetricsRegistry.record_takeover` tracks outcomes and durations
- [x] Failure metrics — `MetricsRegistry.record_failure` tracks counts by component and error class
- [x] Phase 17 tests — `tests/test_observability.py` passes locally (351 total passed, Ruff clean; pending push/CI)
- [ ] Phase 17 completion audit — `docs/PHASE_17_PROGRESS_AUDIT.md` created; push/CI and production telemetry sink wiring remain pending

## Phase 18 — Latency & Cost
- [x] STT latency — evaluated via `CallLatencySample.stt_ms` against `TimeoutBudgets.stt_timeout_seconds` (pending push/CI & live measurements)
- [x] LLM TTFT — evaluated via `CallLatencySample.llm_ttft_ms` against `TimeoutBudgets.llm_ttft_seconds`
- [x] TTS first-audio latency — evaluated via `CallLatencySample.tts_first_audio_ms` against `TimeoutBudgets.tts_first_audio_seconds`
- [x] End-to-end latency — evaluated via `CallLatencySample.e2e_first_audio_ms` against `TimeoutBudgets.e2e_response_seconds`
- [x] Barge-in latency — evaluated via `CallLatencySample.barge_in_ms` against `TimeoutBudgets.barge_in_ms`
- [x] Telephony latency — evaluated via `CallLatencySample.telephony_ms` against `TimeoutBudgets.media_connect_seconds`
- [x] Per-call cost — `calculate_call_cost` computes telephony/STT/LLM/TTS/recording breakdown
- [x] Daily/monthly budget — `BudgetGuard` enforces per-call, daily, and monthly UTC spend caps
- [x] Call-duration limits — `BudgetGuard` enforces `max_call_duration_seconds`
- [x] Optimization pass — `evaluate_latency_budgets` identifies slowest stage and emits targeted hints; fixed `UtteranceBuffer` continuation bug in Phase 19 matrix
- [ ] Phase 18 completion audit — `docs/PHASE_18_PROGRESS_AUDIT.md` created; push/CI and live-call measurements remain pending

## Phase 19 — Testing
- [x] Unit tests — comprehensive suite across all phases (361 total passed, Ruff clean; pending push/CI)
- [x] Integration tests — route, WebSocket, coordinator, repository, dashboard, and RBAC tests passing
- [x] End-to-end call tests — `tests/test_phase19_e2e_matrix.py` exercises Phases 5–18 together deterministically
- [x] Long-call tests — 550-frame continuous stream test verified bounded chunking (caught & fixed `UtteranceBuffer` continuation bug)
- [x] Noisy-audio tests — continuous high-energy VAD/buffer test passing
- [x] Repeated-interruption tests — `BargeInDetector` + `RepeatedBargeInController` cap verified
- [x] Network-failure tests — WS reconnect exhaustion → safe fallback/termination verified
- [x] Provider-failure tests — fail-closed adapter & recovery fallback tests passing across telephony/AI/notifications/integrations
- [x] Takeover tests — 7-step takeover, timeout, active-leg failure, and disconnect tests passing
- [x] Security tests — `tests/test_security_privacy.py` and prompt-injection/redaction E2E regressions passing
- [x] Regression tests — all prior regressions preserved (361/361 passing)
- [ ] Phase 19 completion audit — `docs/PHASE_19_PROGRESS_AUDIT.md` created; push/CI and live telephony call tests remain pending

## Phase 20 — Beta / Production
- [x] One-number beta — `BetaScopeConfig` allowlist gate implemented and tested (`is_one_number_beta`); live number rollout pending
- [x] One-user beta — `BetaScopeConfig` operator allowlist gate implemented and tested (`is_one_user_beta`); live user rollout pending
- [ ] Real-call validation — runbook created in `docs/BETA_PRODUCTION_RUNBOOK.md`; blocked pending live Exotel/OpenAI credentials and deployment
- [ ] Monitoring — Phase 17 observability primitives implemented; production telemetry collector deployment pending
- [x] Bug fixes — fixed CI `BLE001`, AgentStream `TypeError`/close handling, webhook idempotency/400, classifier word boundaries, `UtteranceBuffer` max-frame continuation, Python 3.11 typing compatibility
- [x] Production readiness audit — fail-closed `evaluate_production_readiness()` gate implemented and documented in `docs/PHASE_20_PROGRESS_AUDIT.md`
- [x] Full roadmap completion audit — `docs/FULL_ROADMAP_STATUS.md` records honest Phase 0–20 status and remaining live gates
- [ ] Release — blocked pending push/CI, live credentials, beta validation, and production readiness sign-off

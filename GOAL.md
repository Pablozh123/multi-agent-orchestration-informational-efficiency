# GOAL.md

Die BA-Thesis ist am 07.08.2026 abgeschlossen. Alles ab „Archiv:
abgeschlossene Thesis-Ziele" ist historisch und steuert keine Arbeit
mehr.

## Active Goal

goal_id: goal-crypto-updown-edge-001
title: Ausführbarkeit von Krypto-Up/Down-Arbitrage und Zeitvorteilen prüfen
status: active
phase: Monitor-v2, begrenzte öffentliche Daten und deterministische Paper-Replays
why:
- Folgeauftrag 17.12.2026. Frühere Untersuchungen mit Tiefe, Gebühren,
  Timing, künstlicher Verzögerung und Standort-Sensitivität fortsetzen.
scope:
- Vorhandene Archive und Monitor-v2, öffentliche Read-only-Marktdaten von
  Polymarket, Referenzfeeds, CEX, DEX und Optionsmärkten.
- Begrenzte validierte Aufzeichnungen, Mocks vor neuen Live-Konnektoren,
  deterministische Python-Auswertung und Methodik.
out_of_scope:
- Orders, Wallets, Credentials, autonome Ausführung, Cloud-Deployment,
  Runtime-Agenten, Renditegarantien und Änderungen an bestehenden Bots.
acceptance_criteria:
- Genau ein aktives Ziel. Marktregeln, Auszahlung und Zeitanker getrennt.
- Ausführbare Buchseite, Tiefe, Gebühren, zeitversetzte Beine, fehlende Fills
  und offene Risiken prüfen. Papierbefunde und echte Ausführung unterscheiden.
- Modellierte Latenzen getrennt von gemessenen Zeiten berichten.
- Neue Kandidaten ausserhalb der Suche prüfen, Evidenzlücken ausweisen.
next_commit: feat(analysis): teste Krypto-Up/Down mit Tiefe und Latenz

## Archiv: frühere ISW-Umsetzungspriorität

Am 07.10.2026 durch den ausdrücklichen Auftrag zur Quellenlatenzanalyse
als aktive Priorität abgelöst. Historischer Zieltext und Parameter bleiben
zur Nachvollziehbarkeit erhalten; sie steuern die aktuelle Untersuchung nicht.

goal_id: goal-isw-ueberraschung-feuerkette-001
title: Feuerkette für ISW-Überraschungen (Signal bis Order-Spezifikation)
status: abgelöst (Quellenlatenzanalyse priorisiert am 07.10.2026)
phase: Live-Strecke: vom Messapparat zur Reaktionsfähigkeit
why:
- Der Rekorder misst seit 22.07. den Vorlauf ISW-Karte -> Polymarket. Die
  Kante existiert ausschliesslich im Moment der Überraschung: Krasnoiarske
  22.07. +82 pp, Oleksiyevo 29.07. +6 pp, Myrne 03.08. +1,5 pp. Gegenüber
  dem bekannten ISW-Stand ist der Markt effizient.
- Das Fenster ist kurz (Krasnoiarske: 18 min 43 s ohne einen Trade), und
  das Signal landet heute nur als Zeile in einer JSONL-Datei. Erkennung
  ohne Reaktionsweg ist wertlos.
- 17 von 17 Kandidaten wurden bestätigt, 0 Flaps. Das Beruhigungsfenster
  von 3600 s hat bisher nichts herausgefiltert, kostet aber die gesamte
  Kante. Mess-Trigger und Feuer-Trigger müssen deshalb getrennt werden.
- Erkennungszeit 118-120 s über drei Ereignisse: das ist ISW's eigener
  Verzug zwischen Feature-Anlage und Layer-Metadaten, nicht unsere
  Poll-Verzögerung. Schneller pollen bringt nichts; der Gewinn liegt
  allein im Weg nach der Erkennung.
parameter (von der Autorin festgelegt, 07.08.2026):
- ask_deckel: 0.60
- einsatz_usdc_je_siedlungsereignis: 100
- wochendeckel_usdc: 400 (also vier Schuss je Woche)
- bulk_grenze: 3 Siedlungsereignisse je Zyklus; darueber feuert
  nichts (Kartenumbau statt Nachrichtenlage)
- marktwahl: kurzdatiertester Markt des Siedlungsereignisses
- start: vor der Go-Prüfung des Messprotokolls (bewusste Abweichung von
  der vorregistrierten Reihenfolge Go -> Paper -> Echtgeld)
deliverables:
- Sofort-Trigger, der am Kandidaten feuert statt nach dem
  Beruhigungsfenster; die Bestätigung läuft unverändert für die Messung
  weiter.
- Gate: Deckung laut Geometrietest UND Ask <= ask_deckel.
- Marktwahl: je Siedlungsereignis genau EIN Markt (der kurzdatierteste).
  Ein Ereignis trifft mehrere Märkte gleichzeitig (Krasnoiarske 3,
  Oleksiyevo 2); ohne diese Regel entsteht mehrfaches Exposure.
- Order-Spezifikation als Ausgabe: Markt-Slug, Token-ID, Seite,
  Max-Preis, Grösse, Zeitstempel, Deadline.
- Wochendeckel im Signal geführt: ist er erreicht, liefert die Kette
  keine Order-Spezifikation mehr, sondern einen Deckel-Hinweis. Das Limit
  greift damit unabhängig von der nachgelagerten Ausführung.
- Fokussierte Tests für Gate, Marktwahl, Deckel-Arithmetik und
  Determinismus.
scope:
- `operations/pipeline/isw_rekorder.py` (Sofort-Trigger)
- neues Modul für Gate, Marktwahl, Deckel und Order-Spezifikation
- zugehörige Tests
out_of_scope:
- Orderplatzierung, Orderstornierung, Trading-Credentials, Wallet-Zugriff,
  authentifizierte Kanäle, autonome Ausführung. Die Kette endet bei der
  Order-Spezifikation; das Auslösen liegt bei der Autorin.
- Änderungen am Messpfad, die die laufende Vorlauf-Messung verfälschen.
acceptance_criteria:
- Genau ein aktives Ziel in dieser Datei.
- Der Sofort-Trigger feuert im selben Zyklus wie die Kandidatenerkennung.
- Die Bestätigungslogik und damit `isw_vorlauf_auswertung` bleiben
  unverändert; die Messreihe darf durch die Feuerkette nicht kippen.
- Je Siedlungsereignis entsteht höchstens eine Order-Spezifikation.
- Der Wochendeckel ist deterministisch geprüft und testgedeckt.
- Kein Order-Pfad, keine Keys, keine Wallet im Repo-Code dieser Kette.
next_commit: feat(ukraine): Feuerkette Signal bis Order-Spezifikation

## Archiv: abgeschlossene Thesis-Ziele

Die folgenden Ziele gehören zur abgeschlossenen BA-Thesis und bleiben nur
als Nachweis stehen.

### Abgeschlossen: H3 Informed-Trading Signature

goal_id: goal-h3-informed-trading-signature-001
title: Build tested H3 informed-trading signature diagnostics
status: abgeschlossen (Thesis abgegeben 07.08.2026)
phase: Phase 13: H3 Informed-Trading Signature Diagnostics
why:
- Exploratory H3 event-wallet profile artifacts exist, but the informed-trading
  signature is not yet implemented as a deterministic, tested module.
- H3 needs an aggregate, distribution-based diagnostic that keeps wallet
  addresses private and preserves the thesis guardrails against causal,
  private-information, misconduct, trading, or profitability claims.
- The 10k source filter must remain metadata only, while all analytical
  scoring remains derived from observed distributions.
deliverables:
- Create `operations/analysis/informed_trading_signature.py`.
- Compute event-window features from `whale_trades`, `polymarket_prices`, and
  `data/events_timeline_seed.csv`: `new_wallet_share`,
  `top1_concentration`, `hhi`, `abnormal_trade_size_z`, `active_wallet_z`,
  `volume_z`, `tier1_lead`, and `suspicion_score`.
- Combine feature ranks with percentile normalization, without arbitrary
  suspicion thresholds.
- Write `data/results/h3_informed_trading_signature.csv`,
  `data/results/h3_informed_trading_signature_metadata.json`, and a figure.
- Add focused tests in `tests/test_informed_trading_signature.py` for value
  ranges, determinism, wallet-address exclusion, and monotonic score response
  to a synthetic activity spike.
scope:
- `operations/analysis/informed_trading_signature.py`.
- `tests/test_informed_trading_signature.py`.
- `data/results/h3_informed_trading_signature.csv`.
- `data/results/h3_informed_trading_signature_metadata.json`.
- `data/results/h3_informed_trading_signature.png`.
- Project workflow docs/status/log updates required before stopping.
out_of_scope:
- Runtime agents, MCP tools, model routing, self-consistency runs, cloud
  deployment, or LLM-calculated metrics.
- Wallet-address output, raw transaction dumps, unrestricted SQL, or default
  prompt-facing raw rows.
- Insider, causal, private-information, misconduct, trading, order-execution,
  or profitability claims.
- New live data collection, authenticated channels, order placement, order
  cancellation, trading credentials, or autonomous execution.
acceptance_criteria:
- Exactly one active goal remains in this file.
- The H3 signature module is deterministic, testable, and runnable from the
  command line.
- Output rows are event-window aggregates only and contain no wallet-address
  column or wallet-address-like values.
- `suspicion_score` is based on distributional percentile ranks of the
  deterministic features, not on fixed thresholds.
- Metadata states the source-filter minimum amount as source metadata only and
  explicitly blocks insider, causality, private-information, trading, and
  profitability interpretations.
- Tests cover value ranges, deterministic repeatability, wallet-address
  exclusion, and monotonic score increase for a synthetic spike.
- `STATUS.md` and `docs/project/WORK_LOG.md` are updated before stopping work.
- `python -m operations.project.review_check` and
  `python -m operations.project.commit_plan` run before final reporting.
next_commit: feat: add h3 informed trading signature diagnostics

### Abgeschlossen: Thesis-Konsolidierung

goal_id: goal-thesis-consolidation-001
title: Consolidate thesis-ready evidence, results, and future agent design
status: abgeschlossen (Thesis abgegeben 07.08.2026)
phase: Phase 12: Thesis Consolidation And Evidence Mapping
why:
- H1-H3 deterministic baseline outputs exist and pass project tests.
- The advisor report is now strong enough as a written update, but the thesis
  still needs a cleaner high-level consolidation layer.
- Methods, claims, interpretations, tables, and figures must map explicitly to
  deterministic artifacts and scientific sources.
- The result presentation should become thesis-ready: a small number of strong
  tables and figures instead of many raw artifacts.
- Future agent improvements may be planned only at a high level while runtime
  agents, MCP tools, model routing, autonomous execution, and unlogged LLM
  interpretation remain deferred.
deliverables:
- Create a deterministic thesis evidence map that links each central method,
  result, interpretation, limitation, and thesis claim to source artifacts and,
  where needed, literature sources.
- Create a compact thesis-ready result package with a deliberately small set
  of selected tables and figures for H1, H2, H3, the monitor prototype, and the
  Swiss referendum side track.
- Mark which outputs are thesis-facing now, descriptive only, blocked, or
  pending later source/result review.
- Document a high-level agent improvement roadmap that respects the project
  guardrails: deterministic Python metrics first, bounded summaries only,
  `llm_audit_log` for later LLM calls, no raw table dumps, max 50 rows, no
  wallet-address exposure by default, no order/trading paths, and no active
  runtime agent implementation.
- Create a submission-readiness board that separates draft-ready thesis work,
  final submission blockers, and deferred future-work/agent items.
- Create a thesis drafting sequence that turns the current gates into the next
  ordered BA writing steps.
- Keep the Swiss referendum track as a bounded post-result side case after the
  14 June 2026 vote result has been mapped; do not add efficiency,
  mispricing, tradeability, or vote-share-superiority claims.
- Keep monitor anomaly review outputs as prototype/appendix material unless
  human review and thesis-use gates later approve them.
scope:
- `operations/analysis/thesis_result_summaries.py`.
- `operations/analysis/thesis_figures.py`.
- New or updated deterministic thesis-consolidation scripts under
  `operations/analysis/`.
- `data/literature/literature_index.csv`.
- `data/results/thesis_*`.
- `docs/research/`.
- `ROADMAP.md`.
- Project workflow docs/status/log updates required before stopping.
out_of_scope:
- Multi-agent orchestration.
- MCP demo implementation.
- Claude Desktop integration.
- Model routing.
- Self-consistency runs.
- Cloud deployment.
- Trading, order placement, order cancellation, authenticated user channels,
  trading credentials, strategy PnL, profitability claims, or autonomous
  execution.
- Calculating metrics with LLMs or agents.
- Exposing raw monitor rows, raw wallet addresses, unrestricted SQL, or more
  than 50 rows through any future default tool surface.
- Claiming causality, private information, misconduct, tradeability,
  profitability, or market inefficiency from monitor labels or Granger tests.
acceptance_criteria:
- Exactly one active goal remains in this file.
- Each thesis-facing method has a deterministic implementation artifact and at
  least one suitable source or methodology reference where needed.
- Each thesis-facing interpretation names the deterministic artifact that
  supports it and its main limitation.
- The curated result package contains a small explicit set of recommended
  tables and figures, not a raw dump of every generated artifact.
- H1/H2/H3 interpretations remain bounded to the deterministic outputs and do
  not rely on LLM-calculated metrics.
- Swiss referendum outputs map the official 14 June 2026 result in a bounded
  final case study and keep vote-share proximity, binary outcome proxy, Source
  Review, and poll-proxy limitations visibly separated.
- Monitor and agent content is framed as prototype, appendix, or future work
  unless deterministic thesis-use gates approve it.
- Future agent pipeline design remains documentation-only and does not activate
  runtime agents, MCP tools, model routing, or unlogged LLM interpretation.
- A future-agent control audit exists so later pipeline improvements are
  mapped to allowed inputs, outputs, audit gates, blocked actions, max-row
  limits, and 0 active runtime rows.
- Submission readiness clearly marks Source Review, Swiss result mapping, and
  DOCX render QA as final gates while allowing bounded draft writing to
  continue.
- The next writing sequence is explicit, artifact-linked, and separates
  bounded draft work, final blockers, appendix-only content, and future work.
- The advisor report contains the current submission-readiness and drafting
  sequence view so the high-level next steps are visible in the Word update.
- The advisor report includes the bounded H1-H2-H3 chapter draft view so the
  Word update shows the 18 prose blocks, method and interpretation mapping,
  literature/source gates, deterministic artifacts, compact table/figure
  package, limitations, and final blockers without claiming Source Review
  completion.
- The advisor report includes the source-gated H1-H2-H3 drafting sequence so
  the Word update shows 15 paragraph-level writing steps, 23 linked Manual
  Source Review rows, 0 final-ready rows, compact table/figure actions,
  final blockers, and inactive future-agent boundaries.
- The advisor report includes the H1-H2-H3 Worksheet-to-Drafting Bridge so the
  Word update shows 23 manual worksheet rows, 12 method rows, 11
  interpretation rows, 9 unique sources, 0 source/artifact gaps, 15
  source-gated writing steps, T2/F1, T3/F2, T4/F3 bindings, and the rule that
  every method and interpretation keeps Source ID, Evidence ID,
  deterministic artifact, Source Review gate, compact table/figure binding,
  inactive future-agent boundary, max 50 rows, and `llm_audit_log` before
  later agent help.
- A short advisor handoff note exists so the Word update can be sent with a
  clear subject, attachment order, discussion-order pointer, questions, and
  scope boundaries.
- A pending advisor feedback log exists so later feedback can be translated
  into small scoped follow-up commits.
- An advisor feedback integration checklist exists so later feedback is mapped
  to one small commit scope with required source/artifact checks, compact
  table/figure boundaries, Swiss/result gates, final QA, and inactive
  future-agent limits.
- The advisor handoff package is updated so the Word report, handoff note,
  readiness board, drafting sequence, feedback log, manual source-review
  follow-up overview, source review, and index appear in one consistent order.
- The advisor handoff note and package now point to the refreshed Word report
  with Source-Gated H1-H2-H3 Drafting Sequence, 15 paragraph-level writing
  steps, 23 linked Manual Source Review rows, 23 pending rows, 0 final-ready
  rows, and the boundary that Review-Access remains paused.
- The advisor handoff note and package now include the Manual Source Review
  Follow-up Overview so the Dozent can see the 23 open H1-H2-H3 review rows
  before Ledger decisions, final citations, or source-status changes.
- An advisor/source-review follow-up plan exists so the path after
  Dozenten-Handoff is explicit: capture feedback, confirm Source Review depth,
  manually review H1/H2/H3 source rows, update the bounded chapter draft,
  recheck final gates, and keep agents future-work-only. It now uses the
  Manual Source Review Follow-up Overview as the compact control point for
  23 open H1-H2-H3 review rows, 9 unique sources, 23 pending rows, 0
  final-ready rows, and no source-status promotion.
- A H1 manual source-review follow-up exists so the first empirical-core
  review slice is startable with 10 H1 source rows, 4 H1 sources, method and
  interpretation Evidence IDs, deterministic artifacts, Page-/Section-Note,
  Claim-Support, Blocked-Wording, Citation-Use, and no automatic source-status
  promotion.
- A H1 source-review decision queue exists so the first empirical-core review
  slice is directly actionable with 10 H1 decision rows, 4 H1 sources, 4 method
  rows, 6 interpretation rows, 7 external locator rows, 3 local PDF rows, T2/F1
  table/figure binding, manual Page-/Section-Note, Claim-Support,
  Blocked-Wording, Citation-Use fields, 0 final-ready rows, no source-status
  promotion, and inactive future-agent boundaries.
- A H1 source-review batch worksheet exists so the first H1 manual batch can
  be filled row-by-row without Review-Access or runtime agents: 10 worksheet
  rows, 4 sources, 4 method rows, 6 interpretation rows, 7 external locator
  rows, 3 local PDF rows, T2/F1 binding, required manual fields
  `review_status`, `page_or_section_note`, `claim_support_decision`,
  `blocked_wording_check`, `citation_use_decision`, `reviewed_by`,
  `reviewed_at`, `review_comment_de`, 10 pending citation rows,
  0 final-release-ready rows, and no source-status promotion.
- A H1 source-review ledger fill guide exists so the 10 H1 worksheet rows can
  be mapped into the Source Review Progress Ledger without Review-Access or
  automation: 10 guide rows, 10 matched ledger rows, 4 sources, 4 method rows,
  6 interpretation rows, 7 external locator rows, 3 local PDF rows, T2/F1,
  allowed Ledger fields `review_status`, `page_or_section_note`,
  `claim_support_decision`, `blocked_wording_check`,
  `citation_use_decision`, `reviewed_by`, `reviewed_at`,
  `review_comment_de`, preserved_manual_fields regeneration check,
  0 final-release-ready rows, no final citation, no source-status promotion,
  no runtime agents, max 50 rows, and `llm_audit_log` before later agent help.
- A H2 manual source-review follow-up exists so the second empirical-core
  review slice is startable with 5 H2 source rows, 3 H2 sources, method and
  interpretation Evidence IDs, deterministic artifacts, Page-/Section-Note,
  Claim-Support, Blocked-Wording, Citation-Use, Kausalclaim-Grenze, and no
  automatic source-status promotion.
- A H2 source-review decision queue exists so the second empirical-core review
  slice is directly actionable with 5 H2 decision rows, 3 H2 sources, 3 method
  rows, 2 interpretation rows, 4 external locator rows, 1 local PDF row, T3/F2
  table/figure binding, manual Page-/Section-Note, Claim-Support,
  Blocked-Wording, Citation-Use, Kausalclaim-Grenze fields, 0 final-ready
  rows, no source-status promotion, and inactive future-agent boundaries.
- A H2 source-review batch worksheet exists so the second manual batch can be
  filled row-by-row with the H2 Kausalclaim-Grenze visible: 5 worksheet rows,
  3 sources, 3 method rows, 2 interpretation rows, 4 external locator rows,
  1 local PDF row, T3/F2 binding, required manual fields
  `review_status`, `page_or_section_note`, `claim_support_decision`,
  `blocked_wording_check`, `citation_use_decision`, `reviewed_by`,
  `reviewed_at`, `review_comment_de`, 5 pending citation rows,
  0 final-release-ready rows, no Kausalclaims, and no source-status
  promotion.
- A H2 source-review ledger fill guide exists so the 5 H2 worksheet rows can
  be mapped into the Source Review Progress Ledger without Review-Access or
  automation: 5 guide rows, 5 matched ledger rows, 3 sources, 3 method rows,
  2 interpretation rows, 4 external locator rows, 1 local PDF row, T3/F2,
  Kausalclaim-Grenze, allowed Ledger fields `review_status`,
  `page_or_section_note`, `claim_support_decision`,
  `blocked_wording_check`, `citation_use_decision`, `reviewed_by`,
  `reviewed_at`, `review_comment_de`, preserved_manual_fields regeneration
  check, 0 final-release-ready rows, no Kausalclaims, no final citation,
  no source-status promotion, no runtime agents, max 50 rows, and
  `llm_audit_log` before later agent help.
- A H3 manual source-review follow-up exists so the third empirical-core
  review slice is startable with 8 H3 source rows, 4 H3 sources, wallet and
  Granger method Evidence IDs, interpretation Evidence IDs, deterministic
  artifacts, Page-/Section-Note, Claim-Support, Blocked-Wording,
  Citation-Use, Granger-Grenze, Wallet-Grenze, and no automatic source-status
  promotion.
- A H3 source-review decision queue exists so the third empirical-core review
  slice is directly actionable with 8 H3 decision rows, 4 H3 sources, 5 method
  rows, 3 interpretation rows, 2 external locator rows, 6 local PDF rows, T4/F3
  table/figure binding, manual Page-/Section-Note, Claim-Support,
  Blocked-Wording, Citation-Use, Granger-Grenze, Wallet-Grenze fields, 0
  final-ready rows, no source-status promotion, and inactive future-agent
  boundaries.
- A H3 source-review batch worksheet exists so the third manual batch can be
  filled row-by-row with Granger-Grenze and Wallet-Grenze visible: 8 worksheet
  rows, 4 sources, 5 method rows, 3 interpretation rows, 2 external locator
  rows, 6 local PDF rows, T4/F3 binding, required manual fields
  `review_status`, `page_or_section_note`, `claim_support_decision`,
  `blocked_wording_check`, `citation_use_decision`, `reviewed_by`,
  `reviewed_at`, `review_comment_de`, 8 pending citation rows,
  0 final-release-ready rows, no Kausalclaims, no Wallet-Adressen, no Trading
  or Profitabilitaetsclaims, and no source-status promotion.
- A H3 source-review ledger fill guide exists so the 8 H3 worksheet rows can
  be mapped into the Source Review Progress Ledger without Review-Access or
  automation: 8 guide rows, 8 matched ledger rows, 4 sources, 5 method rows,
  3 interpretation rows, 2 external locator rows, 6 local PDF rows, T4/F3,
  Granger-Grenze, Wallet-Grenze, allowed Ledger fields `review_status`,
  `page_or_section_note`, `claim_support_decision`,
  `blocked_wording_check`, `citation_use_decision`, `reviewed_by`,
  `reviewed_at`, `review_comment_de`, preserved_manual_fields regeneration
  check, 0 final-release-ready rows, no Kausalclaims, no
  Private-Information-Beweise, no arbitrary whale thresholds, no
  Wallet-Adressen, no Trading- or Profitabilitaetsclaims, no final citation,
  no source-status promotion, no runtime agents, max 50 rows, and
  `llm_audit_log` before later agent help.
- A consolidated source-review worksheet overview exists so the H1, H2, H3
  manual worksheets are visible in one H1/H2/H3/TOTAL control artifact:
  4 overview rows, 23 worksheet rows, 9 unique sources, 12 method rows,
  11 interpretation rows, 13 external locator rows, 10 local PDF rows,
  23 pending citation rows, 0 final-release-ready rows, T2/F1, T3/F2,
  T4/F3 bindings, H2 Kausalclaim-Grenze, H3 Granger-Grenze and
  Wallet-Grenze, and no source-status promotion.
- A H1-H2-H3 worksheet drafting bridge exists so the manual worksheets now
  feed the bounded BA writing sequence directly: 4 bridge rows, 23 worksheet
  rows, 12 method rows, 11 interpretation rows, 9 unique sources,
  0 source/artifact gap rows, 23 pending citation rows, 15 source-gated
  drafting steps, 0 final-release-ready rows, T2/F1, T3/F2, T4/F3 bindings,
  and the rule that every method and interpretation keeps Source ID, Evidence
  ID, deterministic artifact, compact table/figure binding, Source Review
  gate, inactive future-agent boundary, max 50 rows, and `llm_audit_log`
  before later agent help.
- A consolidated H1-H2-H3 decision queue overview exists so the operative
  review path is visible in one compact control artifact: 3 overview rows,
  23 decision rows, 9 unique sources, 12 method rows, 11 interpretation rows,
  13 external locator rows, 10 local PDF rows, 23 pending queue rows, 0
  final-ready rows, 0 source-status change rows, T2/F1, T3/F2, T4/F3 bindings,
  and inactive future-agent boundaries.
- A H1-H2-H3 decision queue ledger alignment exists so the operative
  Decision-Queue overview, the three detail queues, and the Source Review
  Progress Ledger are structurally reconciled before manual Ledger updates:
  3 alignment rows, 23 queue rows, 23 ledger rows, 23 matched rows,
  0 missing rows, 0 field-mismatch rows, 0 final-ready rows,
  0 source-status change rows, and inactive future-agent boundaries.
- A ledger citation-gate summary exists so H1, H2, H3, and TOTAL final
  citation status are visible before any citation release: 4 summary rows,
  23 ledger rows, 9 unique sources, 12 method rows, 11 interpretation rows,
  23 deterministic-artifact rows, 23 citation-blocked rows, 23 missing
  Page-/Section-Notes, 23 pending Claim-Support rows, 23 pending
  Blocked-Wording rows, 23 pending Citation-Use rows, 0 final-ready rows,
  0 source-status change rows, and inactive future-agent boundaries.
- A manual source-review update checklist exists so the allowed Ledger update
  path is explicit before any manual field is changed: 8 update steps, 23
  Ledger rows in scope, 9 unique sources, 13 external locator rows,
  10 local PDF rows, 23 pending citation rows, 0 final-ready rows,
  0 final-release-ready checklist rows, and explicit allowed fields
  `review_status`, `page_or_section_note`, `claim_support_decision`,
  `blocked_wording_check`, `citation_use_decision`, `reviewed_by`,
  `reviewed_at`, and `review_comment_de`.
- A source review batch execution plan exists so the 23 H1-H2-H3 manual
  review rows are ordered into 4 batches: H1 10 rows, H2 5 rows, H3 8 rows,
  TOTAL 23 rows, 9 unique sources, 12 method rows, 11 interpretation rows,
  13 external locator rows, 10 local PDF rows, 23 pending citation rows,
  0 final-ready rows, 0 source-status change rows, 0 final-release-ready
  rows, 8 update checklist steps, and inactive future-agent boundaries.
- A high-level next-step control summary exists so the project can move from
  mapped evidence to BA writing without Review-Access: 7 control rows, 4
  thesis-facing methods, 4 thesis-facing interpretations, 23 H1-H2-H3
  Source-Links, 31 total method/interpretation Source-Links, 5 core tables,
  4 core figures, 4 source-review batch rows, 23 pending citation rows,
  0 final-release-ready rows, 7 future-agent safety rows, 0 active runtime
  agent rows, Swiss/Monitor gates, DOCX-QA, max 50 rows, and `llm_audit_log`
  boundaries.
- A high-level thesis writing handoff exists so BA writing can continue
  without Review-Access in one operative 7-row view: project frame, H1, H2,
  H3, compact table/figure integration, manual Source Review/Citation Gate,
  and Agent/Swiss/Final-QA boundary. It keeps 23 worksheet rows, 12 method
  rows, 11 interpretation rows, 0 source/artifact gaps, 15 drafting steps,
  5 core tables, 4 core figures, T2/F1, T3/F2, T4/F3, 23 pending citation
  rows, 0 final-submission-ready rows, 0 active runtime-agent rows,
  max 50 rows, `llm_audit_log`, no final citation, no source-status
  promotion, and no runtime-agent activation visible.
- A consolidated H1-H2-H3 manual source-review follow-up overview exists so
  the 23 open empirical-core review rows are visible in one compact control
  artifact with 9 unique sources, method/interpretation counts, access-route
  counts, final citation blockers, and inactive future-agent boundaries.
- The high-level project view explicitly answers the path forward without
  Review-Access: advisor feedback, source review, H1-H3 writing,
  table/figure integration, Swiss result gate, and final QA.
- The high-level project view now carries the completed H1/H2/H3 Source Review
  Decision Queues as the operative next review path: 10/5/8 manual rows, 23
  total rows, 0 final-ready rows, T2/F1, T3/F2, T4/F3 bindings, and no
  source-status promotion.
- The advisor checklist contains a recommended discussion order for the next
  Betreuung so the high-level path can be discussed quickly.
- A goal-completion audit exists so achieved evidence and remaining final
  gates are separated before any completion claim. It now includes the
  future-agent safety case as proof that later agent ideas remain
  documentation-only/deferred with 7 safety rows, 0 active safety rows, max 50
  rows, bounded inputs, `llm_audit_log`, and no runtime activation.
- A source-access audit exists so local PDF/HTML sources and external
  locator-review sources are separated before manual Source Review.
- A source-structure inventory exists so local source files can be prepared
  for manual Source Review without content interpretation, source-status
  promotion, or thesis-facing claims.
- Source-review decision packets exist so each Evidence-Source packet has a
  pending manual decision row for Page-/Section-Note, claim support,
  blocked-wording check, and final citation gate.
- A traceability audit exists so thesis-facing methods, interpretations,
  tables, and figures are checked against deterministic artifacts, literature
  IDs, limitations, captions, and final source-review gates before BA writing.
- A method/interpretation source coverage audit exists so every method and
  interpretation link is checked against `literature_index.csv`, citation
  readiness, deterministic primary artifacts, limitations, and remaining
  Source Review gates before BA writing.
- A H1-H2-H3 core writing package exists so each empirical core section binds
  methods, interpretations, literature IDs, deterministic artifacts, selected
  tables, selected figures, limitations, blocked wording, and Source Review
  gates before BA drafting.
- The thesis chapter draft integrates the H1-H2-H3 core mapping directly, so
  each empirical chapter shows method Evidence IDs, interpretation Evidence
  IDs, literature IDs, deterministic artifacts, selected table, selected
  figure, limitations, blocked wording, and Source Review gate in the prose
  draft.
- Bounded H1-H2-H3 source-review notes exist so the empirical core can be
  reviewed source-by-source with Page-/Section-Notes, Claim-Support decisions,
  Blocked-Wording checks, selected table/figure context, and no automatic
  source-status promotion.
- A source-review progress ledger exists so H1-H2-H3 manual review decisions
  can be preserved across regenerations without automatic source-status
  promotion or final citation claims.
- A H1-H2-H3 manual source-review execution pass exists so the empirical core
  has a source-by-source work order with Evidence IDs, selected tables/figures,
  deterministic artifacts, coverage checks, ledger states, Page-/Section-Note
  outputs, Claim-Support decisions, Blocked-Wording checks, Citation-Use gates,
  and no automatic source-status promotion.
- A source-review progress protocol exists so thesis-facing method coverage,
  interpretation coverage, compact result-package use, manual ledger flow,
  final citation gates, H1-H2-H3 drafting, and future-agent boundaries are
  ordered before continued BA writing. It now uses the Manual Source Review
  Follow-up Overview as the compact pre-Ledger control point for 23 open
  H1-H2-H3 review rows, 9 unique sources, 23 pending rows, 0 final-ready rows,
  and no source-status promotion.
- A source-review chapter handoff exists so H1-H2-H3 can be written chapter by
  chapter with Evidence IDs, literature IDs, deterministic artifacts, selected
  tables/figures, open Source Review rows, blocked wording, limitations, and
  future-agent boundaries visible before final citation. It now validates each
  chapter against the Manual Source Review Follow-up Overview before Ledger
  updates, keeping H1/H2/H3 detail-start files, pending rows, final-ready rows,
  and no source-status promotion visible.
- A chapter-level source-review checklist exists so H1-H2-H3 writing can be
  checked against coverage, literature review, result-package integration,
  limitations, blocked wording, final citation gates, and future-agent
  boundaries before final submission. It now uses the Manual Source Review
  Follow-up Overview in literature-review and final-citation checks, requiring
  the Overview-/Ledger-Abgleich before Ledger updates or final citation.
- A H1-H2-H3 drafting checklist exists so each empirical core chapter can be
  drafted in a fixed order: method setup, result statement, interpretation
  boundary, table/figure integration, Source Review citation gate, and
  future-agent boundary. It now carries the Manual Source Review Follow-up
  Overview-/Ledger-Abgleich into every source-review-and-citation drafting
  step before any final citation.
- A bounded H1-H2-H3 chapter draft exists so the empirical core has ordered
  prose blocks for method setup, result statement, interpretation boundary,
  table/figure integration, Source Review citation gate, and future-agent
  boundary without new metrics, raw artifact dumps, or final citation claims.
  It now carries the Manual Source Review Follow-up Overview-/Ledger-Abgleich
  into each H1/H2/H3 Source Review citation gate before final citation or
  source-status changes.
- The H1-H2-H3 bounded chapter draft carries source-coverage counts per
  chapter so each writing pass sees source links, unique source IDs, zero
  coverage gaps, and final Source Review blockers before prose is expanded.
- A H1-H2-H3 source-gated writing pass exists so the empirical core has three
  connected chapter drafts that preserve Evidence IDs, source coverage,
  deterministic artifacts, compact table/figure choices, limitations,
  blocked wording, Source Review gates, and inactive future-agent boundaries.
  It now carries the Manual Source Review Follow-up Overview-/Ledger-Abgleich
  through all three connected chapter drafts before final citation or
  source-status changes.
- A H1-H2-H3 source-gated thesis drafting pass exists so the empirical core
  has a paragraph-level writing sequence for method/result setup,
  interpretation/limitation, table/figure integration, manual Source Review
  execution, final gates, and future-agent boundaries while linking the 23
  manual Source Review rows and preserving 0 final-submission-ready rows. It
  now keeps the Manual Source Review Follow-up Overview-/Ledger-Abgleich
  visible in all review-action and finalgate rows.
- The main thesis chapter draft contains Source-Gated Integration blocks for
  H1, H2, and H3, so each empirical chapter now shows method binding,
  interpretation binding, literature IDs, deterministic artifacts, source
  coverage counts, selected table/figure IDs, final citation blockers, and
  inactive future-agent boundaries in the BA prose draft.
- The main thesis chapter draft also contains Source-Gated Drafting Sequence
  blocks for H1, H2, and H3, so the 15 paragraph-level steps, Manual Source
  Review counts, Page-/Section-Note, Claim-Support, Blocked-Wording,
  Citation-Use, compact table/figure integration, final blockers, and inactive
  future-agent boundaries are visible in the BA prose draft. It now carries
  the Manual Source Review Follow-up Overview-/Ledger-Abgleich through the
  H1/H2/H3 Quellengate, Source Review action, Manual Source Review execution,
  Finalgate, and Status lines.
- A future agent-pipeline upgrade plan exists so later source-review,
  evidence-drafting, wording, table/figure, advisor, monitor, and bounded MCP
  improvements are documented without activating runtime agents.
- The future agent-pipeline upgrade plan remains documentation-only but now
  anchors every future assistance role after the H1-H2-H3
  Worksheet-Drafting Bridge: 7 rows, 6 documentation-only rows, 1 deferred
  row, 0 active runtime rows, 23 worksheet rows, 12 method rows,
  11 interpretation rows, 0 source/artifact gaps, 15 drafting steps,
  tables T2-T4, figures F1-F3, Human-Owner, safe value, Proof-Artifact,
  Failure-Mode, bounded input/output limits, max 50 rows, `llm_audit_log`,
  and blocked actions for every future assistance role.
- A future-agent safety case exists so later agent ideas are checked against
  the current deterministic evidence lock: 4 thesis-facing methods, 4
  thesis-facing interpretations, 23 H1-H2-H3 Source-Links, 31 total
  method/interpretation Source-Links including Monitor/Swiss, 23 open manual
  Source Review rows, 5 core tables, 4 core figures, Swiss/result gates,
  DOCX-QA, bounded access, max 50 rows, `llm_audit_log`, and 0 active runtime
  rows before any future activation.
- A thesis final gate board exists so bounded draft permission, final
  submission readiness, evidence counts, blockers, Source Review, Swiss
  official result, DOCX render QA, project checks, and future-agent boundaries
  are separated in one highlevel artifact.
- Tests cover the generated evidence map and curated result package where
  reasonable.
- `STATUS.md` and `docs/project/WORK_LOG.md` are updated before stopping work.
- Review checks pass before recommending a commit.
next_commit: docs: update project control workflow

## Scoped Side Goal: Echtgeld Pilot Watcher (read-only)

goal_id: goal-pilot-watcher-readonly-001
status: abgelaufen (Fenster 2026-07-16 bis 2026-08-02 vorbei)
source: docs/project/PILOT_PROTOKOLL_ECHTGELD_2026-07-11.md (version 2) and
docs/project/REPLAY_NACHWEIS.md
scope:
- `operations/pilot/watcher.py`, `tests/test_pilot_watcher.py`, and bounded
  CSV/JSON outputs under `pilot/` (signals, trades template, run metadata).
allowed (explicit live-data scoping per AGENTS.md read-only rule):
- Read-only public Gamma market discovery and public CLOB order books for the
  two preregistered pilot arms; bounded outputs (max 50 signals per run).
blocked (unchanged from AGENTS.md):
- Order placement, order cancellation, trading credentials, authenticated
  channels, autonomous execution, and profitability claims.
notes:
- Trades are executed manually by the author and logged in `pilot/trades.csv`;
  the watcher only surfaces rule-conform candidates. Arm-1 hits are candidates
  that require a manual reference check before any action.

## Running Side Goal

- `goal-swiss-referendum-efficiency-001` is no longer a live data-collection
  track. The official 14 June 2026 result is mapped in a bounded final case
  study; final thesis use still waits on Source Review and careful citation
  wording. Do not add efficiency, mispricing, tradeability, or
  vote-share-superiority claims from this side case.

## Paused Previous Goal

- `goal-monitor-anomaly-review-queue-001` remains paused. Its deterministic
  queue and static access contract exist, but further review-access work is
  intentionally deferred while the thesis is consolidated.

- `goal-monitor-detection-backtest-wallet-graph-001` remains paused as a broad
  monitor expansion goal.

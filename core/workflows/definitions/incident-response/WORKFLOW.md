---
name: incident-response
version: 1
description: "Respond to active security incidents with rapid triage, deep investigation, containment, and documentation. Follows NIST IR framework."
use_case: "Active incident response -- an alert fires and the SOC needs to triage, investigate, contain, and document."
trigger_examples:
  - "Run incident response on finding f-20260215-abc123"
  - "We have an active incident -- ransomware detected on HOST-42"
  - "Respond to this critical alert"
  - "IR workflow for this phishing finding"
run_kind: investigate
objectives:
  - "Classify the alert and decide whether it warrants response"
  - "Establish root cause, attack vector and blast radius"
  - "Contain the threat and plan eradication and recovery"
  - "Produce a record of what happened and what was done"
---

# Incident Response Workflow

Respond to an active security incident. Classify the alert and decide whether it warrants a response. Establish the root cause, the attack vector, and the blast radius. Propose containment and draft eradication and recovery plans. Leave a record of what was found and what remains unverified.

For a confirmed incident, hand the case to the operator's **Incident workflow** on its Summary. Draft suggestions and cite evidence; don't declare the incident, accept ownership or handoff, approve containment, attest recovery, or close it. A vendor request receipt is not confirmed containment. Missing telemetry is a blocker, not negative evidence. Report the evidence, the next check, and the named owner rather than filling in a missing observation.

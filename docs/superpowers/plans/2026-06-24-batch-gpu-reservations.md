# Batch GPU Reservations Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build whole-node and multi-GPU reservation creation without changing existing per-GPU reservation display.

**Architecture:** Add a batch reservation API beside the current single-GPU endpoint. Reuse the current reservation payload validation, conflict detection, metadata storage, and dashboard rendering.

**Tech Stack:** FastAPI, Pydantic, vanilla HTML/CSS/JavaScript.

---

### Task 1: Backend Batch API

**Files:**
- Modify: `gpu-hot-hub/center.py`
- Test: `gpu-hot-hub/tests/test_batch_reservations.py`

- [ ] Write a failing test that posts a batch reservation to two GPUs and verifies both receive reservations.
- [ ] Add `ReservationBatchPayload` with `gpu_indices`, `start`, `end`, `user`, and `purpose`.
- [ ] Add `POST /api/meta/reservations/{node_id}/batch`.
- [ ] Validate all GPU indexes, reject an empty target list, check every target for conflicts before writing, and return HTTP 409 if any target conflicts.
- [ ] Run the test and confirm it passes.

### Task 2: Frontend Batch Selection

**Files:**
- Modify: `gpu-hot-hub/index.html`

- [ ] Add a target selector block to the existing reservation panel.
- [ ] Track selected reservation GPU indexes in JavaScript.
- [ ] Show the reservation panel for node selection and GPU selection.
- [ ] Default node selection to all GPUs, and GPU selection to the clicked GPU.
- [ ] Save through the new batch endpoint when multiple targets are selected.
- [ ] Update local `globalNodes[node_id].gpu_reservations` for every returned GPU reservation.

### Task 3: Verification

**Files:**
- Use: `gpu-hot-hub/.venv`

- [ ] Run backend tests.
- [ ] Restart Uvicorn.
- [ ] Submit a sample batch reservation through the API.
- [ ] Confirm `/api/nodes` shows reservations on multiple GPUs.


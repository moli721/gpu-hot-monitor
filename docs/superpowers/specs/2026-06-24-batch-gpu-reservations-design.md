# Batch GPU Reservations Design

## Goal

Allow an admin to reserve a whole machine or several GPUs on one machine with one form submission.

## Design

Keep the existing per-GPU reservation storage:

```text
reservations[node_id][gpu_idx] = [reservation, ...]
```

Add one batch API that accepts a node id, a list of GPU indexes, and the same reservation fields used by the single-GPU endpoint. The backend validates all selected GPUs and checks conflicts for every target before writing anything. If any target conflicts, the whole request fails with HTTP 409.

The dashboard shows the reservation form when either a node or a GPU is selected. When a node is selected, all GPUs on that node are selected by default. When a GPU is selected, only that GPU is selected by default, and the admin can add more GPUs from the same node.

Existing per-GPU badges and delete behavior stay unchanged.


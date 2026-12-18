# Local API v1 and project storage

The native worker owns all project writes and engine processes. Desktop, C++ CLI and the official Python MCP bridge use the same API. The legacy qualification executable links the same pipeline adapter library; it remains an explicit regression harness, never a client fallback.

## Connection

Use the Studio-managed worker or start `obliqforge-worker --config <path-to-config.json>` with a prepared configuration. The worker listens on IPv4 loopback on an ephemeral port at `/rpc`. The private runtime's `discovery.json` gives the URL and token-file location. Send the token in the `Authorization: Bearer ...` header and keep it out of URLs and logs. Each restart rotates the token. The worker rejects nonempty browser Origin headers. Runtime and project locks prevent concurrent writers and allow recovery after a worker exits.

A request is one JSON object, not a batch. Notifications are ignored and do not start work. Use a string or number request ID:

~~~json
{"jsonrpc":"2.0","id":"request-1","method":"job_status","params":{"api_version":1,"project_id":"PROJECT_UUID","job_id":"JOB_UUID"}}
~~~

Successful replies have `jsonrpc`, the same `id`, and `result.api_version: 1`. Error replies have `error.code`, `error.message`, and `error.data.recoverable`. Transport failure after submission is an uncertain outcome: repeat the identical creating request with its original idempotency key. Losing a connection or timing out never requests cancellation.

The machine-readable [schema](../api/v1.schema.json) uses JSON Schema 2020-12. Its `x-methods` entries point to each native request/result definition. Separate `mcp_*_params` preserve the narrower SDK tool schemas. The worker implements equivalent checks directly in C++; it does not load this file at runtime.

## Optimize a model

Start Studio and connect its worker. Use `list_projects` to get the project ID. Place the FBX or GLB under one of the `read_roots` in the worker's runtime `config.json`. Run these commands from PowerShell 7 with the paths for your workspace.

```powershell
$cli = 'C:/path/to/obliqforge-cli.exe'
$runtime = 'C:/path/to/runtime'
$project = 'your-project-uuid'
$inputModel = @{
    project_id = $project
    path = 'C:/configured-read-root/prop.fbx'
    idempotency_key = [guid]::NewGuid().ToString()
}
$source = & $cli --runtime $runtime import_mesh --params ($inputModel | ConvertTo-Json -Compress) --wait --json | ConvertFrom-Json
$variant = @{
    project_id = $project
    source_artifact_id = $source.artifact_id
    mesh_profile = 'game'
    triangle_limit = 12000
    texture_size = 1024
    idempotency_key = [guid]::NewGuid().ToString()
}
& $cli --runtime $runtime optimize_game_asset --params ($variant | ConvertTo-Json -Compress) --wait --json
```

Use `artifact_info` on the successful result to locate the verified files. If the worker cannot meet the explicit limit, read the failed stage and its logs before changing the budget. [MCP optimizer workflow](mcp.md#optimize-a-model).

New `optimize_game_asset` results include `initial_triangle_target`, `actual_triangles`, `texture_size`, `bake_device_effective`, `uv_coverage_fraction`, `subtexel_surface_fraction` and `tangent_guard_used`. Fractions range from 0 to 1. A different target after a retry can include `budget_change_reason`. Use `quality_status` separately from the job state. Check `manifest.quality.normal_fidelity` for the measured angle and threshold. Older jobs can omit these diagnostics.

To populate an import selector, call `list_artifacts` with `include_imports: true`. Merge the page in `artifacts` with `older_imports` by artifact ID. The latter contains up to 100 earlier imports for the project and does not consume the page limit.

## Methods

Every method has `api_version: 1` in params. Unlisted parameters are rejected. IDs are returned UUIDs. Paths are absolute Windows paths inside configured roots, without reparse points, traversal, ADS or UNC.

| Method | Other parameters | Result |
| --- | --- | --- |
| get_capabilities | none | Implemented methods, profiles and limits |
| doctor | none | Actual executable SHA/help/library-load probes, writable storage, discovered GPU, separately labelled historical 1A evidence |
| create_project | path, name, idempotency_key | project_id, path, name, units |
| open_project | path | Open/recover a project and register it |
| list_projects | none | Currently opened/recovered projects |
| import_photos | project_id, paths[], idempotency_key | Durable queued job_id |
| import_mesh | project_id, path, idempotency_key | Queued static model import from a configured read root |
| optimize_game_asset | project_id, source_artifact_id, mesh_profile?, triangle_limit?, texture_size?, bake_device?, idempotency_key | Queued optimization of an imported master into a checked GLB/OBJ asset |
| plan_pipeline | project_id, profile, fixture? | Stages, quality settings, imported photo count; no computation or precise ETA/VRAM estimate |
| reconstruct | project_id, profile, fixture?, idempotency_key | Durable queued job_id |
| list_jobs | project_id, limit?, before? | Up to 100 job DTOs and next_cursor |
| job_status | project_id, job_id | State, stage, elapsed time, parameters, reports, active owned process identities and result/error |
| job_events | project_id, after?, limit?, job_id? | Ordered durable events and next_cursor |
| job_logs | project_id, job_id, log_id?, offset?, limit? | Available log IDs, bounded UTF-8 text, next_offset and eof |
| cancel_job | project_id, job_id | Current state; queued cancellation is immediate, running cancellation waits for tree termination |
| retry_job | project_id, job_id, idempotency_key, resume? | A new job; resume defaults true; false recomputes from scratch |
| list_artifacts | project_id, limit?, include_imports? | Up to 100 recent rows with publication state. If `get_capabilities.optimizer_history` is true, set `include_imports` to true to receive up to 100 earlier ready model imports in a separate `older_imports` array, with the same integrity fields. |
| artifact_info | project_id, artifact_id | Validated manifest, OBJ path, complete file hashes, provenance and reports |
| get_preview | project_id, artifact_id, index? | One bounded PNG plus MIME, dimensions and hash; index defaults 0 |

`profile` is `cpu` or `cuda`; `fixture` is `custom` (default) or `buddha`. Only locally pinned profiles may name executable files. Public methods cannot supply arbitrary engines, arguments, shell commands or scripts. Planning does not validate cached outputs: the retry runner checks them before reuse.

Creating jobs returns after SQLite commit. Idempotency keys are nonempty strings up to 128 characters. They are stored with a normalized signature in the project's requests table (project creation uses the runtime registry). A reused key with another signature fails with -32009. Retry gets its own key and preserves the previous attempt. It is allowed only for a terminal source job.

`import_mesh` snapshots one static FBX or GLB file of at most 512 MiB and supports embedded textures. `optimize_game_asset` accepts `quality`, `balanced` (default), or `game`. Optional `triangle_limit` (500–1,000,000) is a ceiling. Optional `texture_size` accepts 1024, 2048, or 4096. The preset supplies the default. Use the optimization job's `result.artifact_id` as the source for subsequent LOD or FBX operations.

Read `get_capabilities.bake_device_policies` to discover the bundled optimizer's supported options. For `bake_device`, `gpu_preferred` (default) tries CUDA, HIP and CPU in order. `gpu_required` accepts CUDA or HIP. `cuda_required` and `hip_required` each select only that backend. `cpu_only` skips GPU selection. Installed hardware is checked at execution. Use the completed job's `bake_device_effective` and map receipts to identify the actual backend. Historical pinned jobs retain their original scripts.

Log offsets count bytes, not characters; a chunk boundary may split UTF-8. Clients should retain next_offset. Events have monotonically increasing SQLite sequence IDs. Use next_cursor as the next after value; reconnect by reading current job status and then remaining events. No event retention is implemented, so `resync_required` is false and `oldest_sequence` is 1. Events are polled, not pushed. Artifact listing is a bounded latest-results view, not an archive pagination API.

## Limits and errors

Incoming frames/messages are at most 64 KiB; binary messages are rejected. There are at most 16 active connections/in-flight API calls and 60 requests per connection per ten seconds. A socket with more than 1 MiB queued outgoing data is disconnected. Log chunks are at most 65536 bytes, event/job pages 100 entries, preview PNGs 1 MiB. Source photo and OBJ bytes are never JSON responses. A single import accepts at most 10000 entries/photos, with a 512 MiB file limit and bounded image allocation. The MCP bridge further restricts import paths to 256 and metadata to 256 KiB.

| Code | Meaning |
| --- | --- |
| -32700 | JSON parse error |
| -32600 | Invalid JSON-RPC envelope |
| -32601 | Method not implemented |
| -32602 | Invalid parameter |
| -32001 | Unsupported API version |
| -32004 | Unavailable project/artifact/preview |
| -32009 | Idempotency conflict |
| -32010 | Ownership, active-state or creation conflict |
| -32020 | Execution, storage or integrity error (inspect message/logs) |
| -32029 | Request/concurrency/queue limit; retryable |

Authentication and Origin rejection can close the transport without a JSON-RPC error. Missing job IDs currently return a storage error (-32020), not a special not-found code. Clients must handle it. Doctor availability does not qualify a fresh CUDA computation: only a separate real reconstruction with completed native depth-map markers does so.

## Lifetime and durable state

One heavy import/reconstruction runs at a time. Scheduling selects the oldest queued job across opened projects. API dispatch and heavy work use separate QtConcurrent tasks; API and UI event loops remain responsive. Percent is null unless measured, and no exact ETA is invented.

~~~text
queued -> running -> succeeded | failed
queued -> cancelled
running -> cancel_requested -> cancelled
running | cancel_requested --worker crash--> interrupted
terminal --retry_job--> NEW queued UUID
~~~

A cancellation request and final publication acquire `BEGIN IMMEDIATE` and reread state inside that transaction. If publication has committed success, a late cancel is a no-op. If cancellation wins, the artifact is not made ready. Cancellation becomes terminal only after native owned processes stop.

Native children are atomically placed in a Windows Job Object during `CreateProcessW` using `PROC_THREAD_ATTRIBUTE_JOB_LIST`, initially suspended, with a restricted handle inheritance list. `KILL_ON_JOB_CLOSE` terminates descendants if the worker dies. Cancellation terminates that Job Object and waits for its active process count to become zero. Observations use live kernel membership plus PID/creation time/executable identity; cancellation never kills by executable name or by a saved PID alone.

## On-disk layout

~~~text
runtime/
  config.json                  local roots, minimum space, profile hashes
  token, discovery.json       private credentials and current endpoint
  registry.sqlite            project registry and create idempotency
  worker.lock, doctor/        ownership and preserved capability probes
  desktop-state.json         last GUI project path only

project/
  project.json               schema 1, identity, name, unknown scale
  obliqforge.sqlite          WAL/FULL; photos/jobs/requests/artifacts/events
  photos/<SHA256>.<ext>       decoded copied originals; source mappings in DB
  jobs/<job_uuid>/
    job.json, workspace.json
    profile.json             pinned profile snapshot
    prepare-report.json, dense-report.json
    logs/                    copies of engine logs
    checkpoints/             completed stage snapshots and hashes
  artifacts/
    .pending-<artifact_uuid>/
    <artifact_uuid>/
      manifest.json
      master.obj, master.mtl, all referenced atlas images
      validation.json, previews/*.png

configured_ASCII_staging_root/<job_uuid>/
  input/, prepare/, dense/   all native working files and COLMAP sfm.db
~~~

Exact report/log/checkpoint filenames are discoverable in each job directory and status DTO. Native staging is external to the project for engine compatibility with Unicode paths; workspace.json records it. Copy the staging root too when archiving forensic intermediates. The application database is never a COLMAP database. Source files remain untouched; managed copies use content hashes, preserving original names/paths as provenance. Same-name files cannot overwrite each other.

Checkpoints record the inputs, arguments, adapter/profile/tool/validator hashes, phase and file tree. Restoring traverses explicit retry ancestors and takes the latest matching intact completed stage. Dense keys additionally include the actual shared SfM fingerprint. Interrupted stages are rerun; raw depth maps are not reused as checkpoints or shared between CPU and CUDA. A corrupt latest checkpoint falls back to an earlier verified snapshot, with events recording rejection/restoration. All failed originals remain.

## Publication and recovery

1. Independently validate the complete working master with Blender and native checks.
2. Copy it to a fresh `.pending-UUID`, write a manifest, verify every listed SHA.
3. Commit an artifact row in state `publishing`, including the manifest SHA.
4. Rename the complete directory to its final UUID on the same project filesystem.
5. In one SQLite write transaction, check cancellation, mark artifact ready, mark job succeeded and append events.

The filesystem rename and SQLite commit are deliberately separate. Recovery verifies the saved manifest hash and files before promoting a renamed publishing directory. A pending-only or damaged result stays unavailable; abandoned cancellation results never become successful artifacts. Orphan pending directories, failed logs and intermediate outputs are preserved. Corruption of an already ready artifact invalidates it and changes the related success to a failure on recovery. `artifact_info` also checks integrity on every open.

These are software crash/fault tests. They do not qualify physical power loss, storage-controller caches or malicious same-user concurrent edits. Projects and artifacts are immutable by application policy and verified hashes, not by making the entire user-owned directory read-only.


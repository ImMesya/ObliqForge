"""Select a single Cycles compute backend in the current Blender process."""

GPU_ORDER = ("CUDA", "HIP")
POLICIES = {
    "cpu_only": (),
    "gpu_preferred": GPU_ORDER,
    "gpu_required": GPU_ORDER,
    "cuda_required": ("CUDA",),
    "hip_required": ("HIP",),
}


def _devices(prefs, backend):
    # The saved preferences list may contain devices no longer attached. Use
    # the current backend query on Cycles versions that expose it.
    query = getattr(prefs, "get_devices_for_type", None)
    if query is not None:
        devices = query(backend)
    else:
        prefs.get_devices()
        devices = prefs.devices
    return [device for device in devices if device.type == backend]


def _enable(prefs, backend, devices):
    identities = {device.id for device in devices}
    for device in prefs.devices:
        device.use = device.type == backend and device.id in identities
    return [{"name": d.name, "id": d.id, "type": d.type} for d in devices]


def select_device(prefs, cycles, policy, allow_fallback):
    if policy not in POLICIES:
        raise ValueError("INVALID_DEVICE_POLICY")
    reasons = []
    for backend in POLICIES[policy]:
        try:
            prefs.compute_device_type = backend
            devices = _devices(prefs, backend)
        except (TypeError, ValueError, RuntimeError) as exc:
            reasons.append(f"{backend}: {exc}")
            continue
        if not devices:
            reasons.append(f"{backend}: no compatible Cycles device")
            continue
        selected = _enable(prefs, backend, devices)
        cycles.device = "GPU"
        return {"requested": policy, "effective": backend, "devices": selected,
                "cpu_devices_enabled": False, "fallback": False, "unavailable_backends": reasons,
                "evidence": f"Configured exclusive {backend}. Qualification requires completed maps and native Cycles log."}

    fallback = policy != "cpu_only"
    if fallback and not (policy == "gpu_preferred" and allow_fallback):
        raise ValueError("GPU_UNAVAILABLE: " + " / ".join(reasons))
    # Scene-level CPU rendering also works on CPU-only builds with no
    # registered compute devices. Do not probe a GPU for an explicit CPU job.
    cpu = [device for device in prefs.devices if device.type == "CPU"]
    selected = _enable(prefs, "CPU", cpu)
    cycles.device = "CPU"
    return {"requested": policy, "effective": "CPU", "devices": selected,
            "cpu_devices_enabled": True, "fallback": fallback,
            "fallback_reason": " / ".join(reasons) if fallback else None}

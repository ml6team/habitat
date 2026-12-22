"""Probe values for a healthy machine, varied per scenario."""

from habitat_control.core.doctor import DockerInfo, OllamaInfo, Probes


def healthy() -> Probes:
    return Probes(
        python="3.12.13",
        system="Darwin",
        machine="arm64",
        in_container=False,
        data_dir_writable=True,
        docker=DockerInfo(runtimes=("io.containerd.runc.v2", "runc", "runsc")),
        ollama=OllamaInfo(models=("gemma4:e2b", "gemma4:e4b")),
        gateway="ready",
        env_names=("HOME", "PATH", "SHELL"),
        dotenv_files=(),
        google_project=True,
        google_adc=True,
        web_export=True,
        node="v26.8.1",
        pnpm="12.9.0",
        tau_data=None,
    )

"""エージェントと受付サーバーがやり取りする型（教材用の創作）。"""
from dataclasses import dataclass

from parts import ProbeNote


@dataclass
class Environment:
    os: str
    runtime: str


@dataclass
class StepResult:
    name: str
    status: str
    probe: ProbeNote | None = None  # 昔の計測で使っていた項目。いまのエージェントは送らない


@dataclass
class WorkResult:
    job: str
    status: str
    steps: list
    environment: Environment


@dataclass
class ErrorReport:
    job: str
    code: int
    message: str


TYPES = {
    "environment": Environment,
    "step_result": StepResult,
    "work_result": WorkResult,
    "error_report": ErrorReport,
}
NAMES = {cls: name for name, cls in TYPES.items()}

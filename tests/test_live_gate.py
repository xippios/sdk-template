"""The question before the live tests, and the run that starts again (#369): the job ``live`` of a
render's ``live.yml`` asks each address that the package reads once, on the runner that then
runs the tests (#378), and where the upstream's gateway refuses that runner the job
``restart`` starts the workflow anew, or ends red after the third refusal in a row.

Each test reads the renders of ``conftest.py``, and most run a step's own command offline, as
GitHub runs one that names no shell, ``bash -e`` on a file. Nothing here is recorded from an
upstream or from GitHub. Shaped by hand are the stand-ins that the commands find first on
``PATH``, a ``uv`` that runs the tests' own Python, a ``curl`` that gives the answer a test
names and a ``gh`` that starts nothing, each of which writes down its arguments; the answers
themselves, a status and a content type; and the client modules that the question reads and
the metadata of the packages that hold them, since no render is installed here.
"""

import json
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import yaml
from helpers import VARIANTS, dependencies, generate, live_pytest_step, package_dir

# A stand-in writes its arguments as one line of JSON into <name>.jsonl beside it. curl's then
# answers for its last argument, the address, as curl does: the body on the standard output
# unless --output takes it, then --write-out's text with its two variables filled in.
RECORD = """#!{python}
import json, os, sys
from pathlib import Path

name, args = Path(sys.argv[0]).name, sys.argv[1:]
with Path(sys.argv[0] + ".jsonl").open("a") as calls:
    calls.write(json.dumps(args) + "\\n")
"""
UV = """
if args[:3] != ["run", "--no-sync", "python"] or os.environ["UV_FAILS"]:
    sys.exit(2)
os.execv(sys.executable, [sys.executable, *args[3:]])
"""
CURL = """
status, kind, code = json.loads(os.environ["ANSWERS"])[args[-1]]
if "--output" not in args:
    print("<!DOCTYPE html>")
text = args[args.index("--write-out") + 1]
sys.stdout.write(text.replace("%{http_code}", status).replace("%{content_type}", kind))
sys.exit(code)
"""
GH = """
sys.exit(int(os.environ["GH_EXITS"]))
"""

BASE, KEYED = "https://base.example.org", "https://keyed.example.org/api"
# The family's one form of the User-Agent (conventions §6), which ``ClientConfig.user_agent``
# of xippios-core composes from the source's slug and the package's version.
FAMILY_AGENT = "xippios-{}/{} (+https://github.com/xippios)"
AGENT = FAMILY_AGENT.format("example", "1.2.3")
Answer = tuple[str, str, int]
API: Answer = ("401", "application/json", 0)
GATEWAY: Answer = ("403", "text/html", 0)

STARTING_AGAIN = "runner refused by the upstream's gateway, starting again ({} of 3)"
THREE_TIMES = "refused three times in a row by the upstream's gateway"

# The line that the question writes for each request, by whose form step 3 of the render's
# /release-prep counts the requests that a run sent before its tests (#376).
ASKED = "<address>: <status> <content type>"


@dataclass
class Ran:
    """What one step did: its exit code, the lines it wrote, the step outputs it set, and the
    arguments of each call of ``curl`` and of ``gh``."""

    code: int
    lines: list[str]
    outputs: dict[str, str]
    curl: list[list[str]]
    gh: list[list[str]]

    @property
    def asked(self) -> list[str]:
        """The addresses asked, in order."""
        return [args[-1] for args in self.curl]

    @property
    def agents(self) -> list[str]:
        """The ``User-Agent`` of each request, in order."""
        return [args[args.index("--user-agent") + 1] for args in self.curl]


def run_step(
    step: dict[str, Any],
    work: Path,
    *,
    clients: dict[str, str] | None = None,
    installed: dict[str, str] | None = None,
    answers: dict[str, Answer] | None = None,
    env: dict[str, str] | None = None,
    uv_fails: bool = False,
    gh_exits: int = 0,
) -> Ran:
    """``step``'s command in ``work``, with the stand-ins, the client modules ``clients``, each an
    import path under ``xippios`` and its text, and the metadata of the packages
    ``installed``, each a slug and the version installed."""
    assert "shell" not in step, "GitHub's default, `bash -e {0}`"
    bin_dir, code, temp = work / "bin", work / "code", work / "temp"
    for directory in [bin_dir, code, temp]:
        directory.mkdir(parents=True)
    for name, does in {"uv": UV, "curl": CURL, "gh": GH}.items():
        (bin_dir / name).write_text(RECORD.format(python=sys.executable) + does)
        (bin_dir / name).chmod(0o755)
    for path, text in (clients or {}).items():
        module = code / "xippios" / path.replace(".", "/") / "_client.py"
        module.parent.mkdir(parents=True, exist_ok=True)
        module.write_text(text)
    for slug, version in (installed or {}).items():
        name = f"xippios-{slug}"
        metadata = code / f"{name.replace('-', '_')}-{version}.dist-info" / "METADATA"
        metadata.parent.mkdir()
        metadata.write_text(f"Metadata-Version: 2.4\nName: {name}\nVersion: {version}\n")
    script, output = work / "step.sh", work / "output"
    script.write_text(step["run"])
    output.touch()
    done = subprocess.run(
        ["/usr/bin/env", "bash", "-e", str(script)],
        cwd=work,
        env={
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "PYTHONPATH": str(code),
            "RUNNER_TEMP": str(temp),
            "GITHUB_OUTPUT": str(output),
            "GITHUB_REPOSITORY": "xippios/sdk-example",
            "GITHUB_REF_NAME": "main",
            "ANSWERS": json.dumps(answers or {}),
            "UV_FAILS": "1" if uv_fails else "",
            "GH_EXITS": str(gh_exits),
            **(env or {}),
        },
        capture_output=True,
        text=True,
        check=False,
    )

    def calls(name: str) -> list[list[str]]:
        written = bin_dir / f"{name}.jsonl"
        lines = written.read_text().splitlines() if written.is_file() else []
        return [json.loads(line) for line in lines]

    set_by_step = dict(line.split("=", 1) for line in output.read_text().splitlines())
    return Ran(done.returncode, done.stdout.splitlines(), set_by_step, calls("curl"), calls("gh"))


def live_workflow(dst: Path) -> dict[str, Any]:
    parsed = yaml.safe_load((dst / ".github/workflows/live.yml").read_text())
    assert isinstance(parsed, dict)
    return parsed


def step_that_runs(job: dict[str, Any], command: str) -> dict[str, Any]:
    """The one step of ``job`` whose command calls ``command``."""
    (step,) = [s for s in job["steps"] if re.search(rf"\b{command} ", str(s.get("run", "")))]
    return step


def question(dst: Path) -> dict[str, Any]:
    return step_that_runs(live_workflow(dst)["jobs"]["live"], "curl")


def restart(dst: Path) -> dict[str, Any]:
    return step_that_runs(live_workflow(dst)["jobs"]["restart"], "gh")


def client(address: str = "", agent: str = AGENT) -> str:
    """The text of a client module: its ``BASE_URL``, none where a source sends through the
    packages it depends on alone, and the ``config`` whose ``user_agent`` its client sends."""
    lines = ["from types import SimpleNamespace", ""]
    lines += [f"BASE_URL = {address!r}"] if address else []
    lines += [f"config = SimpleNamespace(user_agent={agent!r})"] if agent else []
    return "\n".join([*lines, ""])


# The dependent's render: its own module names no address, as a source's that reads its
# upstream through the packages it depends on alone, and each of those names one.
DEPENDENT = {
    "usda.wasde": client(),
    "example.base": client(BASE),
    "example.keyed": client(KEYED),
}


@pytest.fixture
def dependent(render: Callable[[str], Path]) -> dict[str, Any]:
    """The question of the render that depends on two packages, so it has two addresses."""
    return question(render("dependency"))


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        ("200", "application/json"),
        ("200", "text/html"),
        ("302", "text/html"),
        ("401", ""),
        ("401", "application/json"),
        ("401", "text/html"),
        ("403", ""),
        ("403", "application/json"),
        ("403", "application/json; charset=utf-8"),
        ("403", "text/plain"),
        ("403", "text/html-sandboxed"),
        ("404", "text/html"),
        ("503", "text/html; charset=utf-8"),
    ],
)
def test_an_answer_that_is_not_the_gateways_page_lets_the_tests_run(
    dependent: dict[str, Any], tmp_path: Path, status: str, kind: str
) -> None:
    """Every address is asked once, and the step sets no output, so the pytest step runs: the
    API's own 401 or 403 is an answer of the upstream, and so is a page with another status."""
    answers: dict[str, Answer] = {BASE: (status, kind, 0), KEYED: (status, kind, 0)}
    ran = run_step(dependent, tmp_path, clients=DEPENDENT, answers=answers)
    assert (ran.code, ran.outputs, ran.asked) == (0, {}, [BASE, KEYED])


@pytest.mark.parametrize("code", [6, 7, 28, 35])
def test_a_request_that_fails_lets_the_tests_run(
    dependent: dict[str, Any], tmp_path: Path, code: int
) -> None:
    """A host that does not resolve, refuses the connection, is slow or fails its handshake: curl
    writes the status 000 and ends with an error, the next address is asked all the same, and
    the tests then say what is wrong."""
    failed: Answer = ("000", "", code)
    answers = {BASE: failed, KEYED: failed}
    ran = run_step(dependent, tmp_path, clients=DEPENDENT, answers=answers)
    assert (ran.code, ran.outputs, ran.asked) == (0, {}, [BASE, KEYED])


@pytest.mark.parametrize(
    "kind",
    [
        "text/html",
        "text/html; charset=utf-8",
        "text/html;charset=UTF-8",
        "text/html ; charset=utf-8",
        "Text/HTML",
    ],
)
def test_nothing_is_requested_after_the_gateways_page(
    dependent: dict[str, Any], tmp_path: Path, kind: str
) -> None:
    """A 403 with ``text/html``, whatever follows the type, is the gateway's page: the step says so
    in its output, ends without a failure and asks no further address."""
    page: Answer = ("403", kind, 0)
    first = run_step(
        dependent, tmp_path / "first", clients=DEPENDENT, answers={BASE: page, KEYED: API}
    )
    assert (first.code, first.outputs, first.asked) == (0, {"refused": "true"}, [BASE])
    second = run_step(
        dependent, tmp_path / "second", clients=DEPENDENT, answers={BASE: API, KEYED: page}
    )
    assert (second.code, second.outputs, second.asked) == (0, {"refused": "true"}, [BASE, KEYED])


def test_the_question_is_one_plain_request(dependent: dict[str, Any], tmp_path: Path) -> None:
    """One GET an address, bounded in time, which follows no redirect and tries nothing twice; it
    carries no header but its ``User-Agent``, so no credential, whether or not a module has
    a ``config``."""
    clients = {**DEPENDENT, "example.keyed": client(KEYED, agent="")}
    ran = run_step(dependent, tmp_path, clients=clients, answers={BASE: API, KEYED: API})
    assert ran.asked == [BASE, KEYED]
    for args in ran.curl:
        assert args[args.index("--max-time") + 1] == "30"
        flags = {arg for arg in args if arg.startswith("-")}
        assert flags == {
            "--silent",
            "--show-error",
            "--output",
            "--max-time",
            "--user-agent",
            "--write-out",
        }


@pytest.mark.parametrize(
    ("config", "agent"),
    [
        (f"config = SimpleNamespace(user_agent={AGENT!r})\n", AGENT),
        ("config = SimpleNamespace()\n", FAMILY_AGENT.format("example-keyed", "0.4.2")),
        ("", FAMILY_AGENT.format("example-keyed", "0.4.2")),
    ],
    ids=["config", "config-without-an-agent", "no-config"],
)
def test_the_question_sends_the_familys_user_agent(
    dependent: dict[str, Any], tmp_path: Path, config: str, agent: str
) -> None:
    """The ``user_agent`` of a module's ``config`` goes out as it is, whatever version is
    installed; a module without one is named in the same form, by the slug and the installed
    version of its own package, as its ``config`` would name it (#386)."""
    clients = {**DEPENDENT, "example.keyed": client(KEYED, agent="") + config}
    ran = run_step(
        dependent,
        tmp_path,
        clients=clients,
        installed={"usda-wasde": "0.7.0", "example-base": "0.3.9", "example-keyed": "0.4.2"},
        answers={BASE: API, KEYED: API},
    )
    assert (ran.code, ran.asked, ran.agents) == (0, [BASE, KEYED], [AGENT, agent])


def test_a_package_without_a_version_to_read_keeps_the_familys_form(
    dependent: dict[str, Any], tmp_path: Path
) -> None:
    """Where no metadata names the package's version the question sends ``0.0.0``, which the
    render's ``_version.py`` gives the ``config`` then, and the next address is asked all
    the same."""
    clients = {**DEPENDENT, "example.base": client(BASE, agent="")}
    ran = run_step(dependent, tmp_path, clients=clients, answers={BASE: API, KEYED: API})
    assert (ran.code, ran.asked) == (0, [BASE, KEYED])
    assert ran.agents == [FAMILY_AGENT.format("example-base", "0.0.0"), AGENT]


def test_an_import_path_with_an_underscore_sends_its_packages_slug(
    template_src: Path, tmp_path: Path
) -> None:
    """A single-API provider whose slug carries a hyphen overrides ``import_path``
    (sdk-core ADR-0006), and the question names its package by the slug all the same."""
    dst = generate(
        template_src, tmp_path / "repo", source_slug="world-bank", import_path="world_bank"
    )
    ran = run_step(
        question(dst),
        tmp_path / "run",
        clients={"world_bank": client(BASE, agent="")},
        installed={"world-bank": "0.2.1"},
        answers={BASE: API},
    )
    assert ran.agents == [FAMILY_AGENT.format("world-bank", "0.2.1")]


@pytest.mark.parametrize(
    ("first", "second", "requests"),
    [
        (API, ("403", "application/json; charset=utf-8", 0), 2),
        (("000", "", 7), ("401", "", 0), 2),
        (GATEWAY, API, 1),
        (API, GATEWAY, 2),
    ],
    ids=["admitted", "failed", "first-refuses", "second-refuses"],
)
def test_each_request_writes_one_line_of_the_form_that_is_counted(
    dependent: dict[str, Any], tmp_path: Path, first: Answer, second: Answer, requests: int
) -> None:
    """The standard output holds one line for each request and nothing else: the address, the
    status and the content type, the status 000 and no type where the request failed, and no
    line for an address that is not asked after the gateway's page."""
    answers = {BASE: first, KEYED: second}
    ran = run_step(dependent, tmp_path, clients=DEPENDENT, answers=answers)
    assert len(ran.asked) == requests
    lines = []
    for address in ran.asked:
        status, kind, _ = answers[address]
        line = ASKED.replace("<address>", address).replace("<status>", status)
        lines.append(line.replace("<content type>", kind))
    assert ran.lines == lines


def test_release_prep_names_the_form_of_the_lines_it_counts(variant: tuple[str, Path]) -> None:
    """The command names the form that the test above holds the workflow to."""
    _, dst = variant
    text = " ".join((dst / ".claude/commands/release-prep.md").read_text().split())
    assert f"`{ASKED}`" in text


@pytest.mark.parametrize(
    ("clients", "asked"),
    [
        ({**DEPENDENT, "usda.wasde": client("https://own.example.org")}, 3),
        ({**DEPENDENT, "example.keyed": client(BASE)}, 1),
        ({**DEPENDENT, "example.base": client()}, 1),
        ({**DEPENDENT, "example.base": "raise RuntimeError('at import')\n"}, 1),
        ({"example.keyed": client(KEYED)}, 1),
        ({"usda.wasde": client()}, 0),
        ({}, 0),
    ],
    ids=["own-first", "same-twice", "none-in-one", "broken", "missing", "none", "no-module"],
)
def test_the_addresses_are_the_ones_the_code_names(
    dependent: dict[str, Any], tmp_path: Path, clients: dict[str, str], asked: int
) -> None:
    """Each package's ``BASE_URL``, the source's own first, an address that two of them name once;
    a module without one, a module that cannot be imported and a package without a client
    module leave the others, and where none names an address the tests run as before."""
    addresses = ["https://own.example.org", BASE, KEYED]
    named = [a for a in addresses if any(a in text for text in clients.values())]
    ran = run_step(dependent, tmp_path, clients=clients, answers=dict.fromkeys(addresses, API))
    assert (ran.code, ran.outputs, ran.asked) == (0, {}, named)
    assert len(ran.asked) == asked


def test_the_tests_run_where_the_addresses_cannot_be_read(
    dependent: dict[str, Any], tmp_path: Path
) -> None:
    """An interpreter that does not start holds no test back either."""
    ran = run_step(dependent, tmp_path, clients=DEPENDENT, uv_fails=True)
    assert (ran.code, ran.outputs, ran.asked) == (0, {}, [])


def test_the_question_reads_the_package_and_each_it_depends_on(
    variant: tuple[str, Path], tmp_path: Path
) -> None:
    """The modules are named from the answers, the source's import path and each dependency's slug
    with dots, as ruff's isort groups name it: with a client module in each, every address is
    asked, in that order, whatever the render."""
    name, dst = variant
    own = package_dir(VARIANTS[name]).replace("/", ".")
    paths = [own, *(d["name"].replace("-", ".") for d in dependencies(VARIANTS[name]))]
    addresses = {path: f"https://{path}.example.org" for path in paths}
    ran = run_step(
        question(dst),
        tmp_path,
        clients={path: client(address) for path, address in addresses.items()},
        answers=dict.fromkeys(addresses.values(), API),
    )
    assert (ran.code, ran.asked) == (0, list(addresses.values()))


def test_a_refused_runner_starts_the_workflow_again_twice(
    keyed_nested: Path, tmp_path: Path
) -> None:
    """The first try has no count, a scheduled run's or a dispatch by hand; each refusal writes its
    line and starts the workflow once, on the same branch, with the count raised, which the
    next run reads; the third in a row starts nothing and ends red with its line."""
    step, count, ended = restart(keyed_nested), "", []
    for n in [1, 2, 3]:
        ran = run_step(step, tmp_path / str(n), env={"GH_TOKEN": "-", "TRY": count})
        ended.append((ran.code, ran.lines))
        assert not ran.curl, "no further request"
        if ran.gh:
            (args,) = ran.gh
            count = args[-1].removeprefix("try=")
            where = ["--repo", "xippios/sdk-example", "--ref", "main"]
            assert args == ["workflow", "run", "live.yml", *where, "--raw-field", f"try={n + 1}"]
        assert bool(ran.gh) is (n < 3)
    assert ended == [
        (0, [STARTING_AGAIN.format(1)]),
        (0, [STARTING_AGAIN.format(2)]),
        (1, [THREE_TIMES]),
    ]


@pytest.mark.parametrize("count", ["0", "3", "4", "10", "x", "-1", "1; true"])
def test_no_count_starts_the_workflow_without_an_end(
    keyed_nested: Path, tmp_path: Path, count: str
) -> None:
    """Only the first and the second try start another run, so no count that a dispatch passes by
    hand makes the workflow start itself without an end."""
    ran = run_step(restart(keyed_nested), tmp_path, env={"GH_TOKEN": "-", "TRY": count})
    assert (ran.code, ran.lines, ran.gh) == (1, [THREE_TIMES], [])


def test_a_new_run_that_does_not_start_is_red(keyed_nested: Path, tmp_path: Path) -> None:
    """A refused run whose successor GitHub does not start is no quiet end."""
    env = {"GH_TOKEN": "-", "TRY": ""}
    assert run_step(restart(keyed_nested), tmp_path, env=env, gh_exits=1).code == 1


def test_the_workflow_wires_the_question_to_the_tests_and_the_restart(
    variant: tuple[str, Path],
) -> None:
    """The question stands in the job ``live`` right before the pytest step, on its runner (#378),
    with no variable handed over; its output skips that step and starts the job ``restart``,
    which waits for ``live``, so the switch ``WORKFLOW_LIVE`` turns both off. ``restart`` alone
    may write, and only to the actions; it is handed the job's token and the count, no secret,
    and checks nothing out. The one input is the count, which a dispatch by hand leaves out."""
    _, dst = variant
    text = (dst / ".github/workflows/live.yml").read_text()
    assert "{{" not in text.replace("${{", ""), "no Jinja survives"
    workflow = live_workflow(dst)
    assert workflow["permissions"] == {"contents": "read"}
    (count,) = workflow[True]["workflow_dispatch"]["inputs"].items()  # `on`, read as a boolean
    assert count[0] == "try"
    assert set(count[1]) == {"description"}, "neither required nor with a default"

    assert list(workflow["jobs"]) == ["live", "restart"]
    live, again = workflow["jobs"].values()
    ask, tests = step_that_runs(live, "curl"), live_pytest_step(workflow)
    assert live["steps"][-2:] == [ask, tests]
    assert set(ask) == {"id", "run"}
    refused = f"steps.{ask['id']}.outputs.refused"
    assert tests["if"] == f"{refused} != 'true'"
    assert live["outputs"] == {"refused": f"${{{{ {refused} }}}}"}
    assert "permissions" not in live, "the workflow's, which reads alone"

    assert again["needs"] == "live"
    assert again["if"] == "needs.live.outputs.refused == 'true'"
    assert again["permissions"] == {"actions": "write"}
    (step,) = again["steps"]
    assert step["env"] == {"GH_TOKEN": "${{ github.token }}", "TRY": "${{ inputs.try }}"}
    assert text.count("github.token") == 1
    assert "${{" not in step["run"] + ask["run"], "no expression's value becomes code"

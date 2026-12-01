"""The transfer routes in core (§5A.4): sftp between a remote store and the cluster, typed by
the researcher in a CPU workspace there; a public download inside a free CPU job; and Globus,
which needs the site's collection ids before it fits.

What each route can't do is said plainly instead: sftp never stores or types a password, and
nothing here deletes.
"""

from __future__ import annotations

import posixpath
import shlex
from typing import Any, ClassVar

from hpcnav.adapters.base import SchedulerAdapter
from hpcnav.mover import Endpoint, MoveRefused, Route, Step
from hpcnav.site.config import SiteConfig

RESUME = "If it stopped part-way, carry on instead of starting again (unverified here)"


class Sftp(Route):
    name: ClassVar[str] = "sftp"
    about: ClassVar[str] = "sftp from a CPU workspace on the cluster; you type the password"

    def why_not(self, src: Endpoint, dst: Endpoint, site: SiteConfig) -> str | None:
        if {src.kind, dst.kind} == {"remote", "cluster"}:
            return None
        return (
            "it copies between a remote store ("
            + (", ".join(site.transfer.remotes) or "none set up")
            + ") and the cluster's storage"
        )

    def steps(
        self, src: Endpoint, dst: Endpoint, site: SiteConfig, options: dict[str, Any]
    ) -> list[Step]:
        remote = src if src.kind == "remote" else dst
        r = site.transfer.remotes[str(remote.remote)]
        user = options.get("user") or r.user or "YOUR-USER-NAME"
        at = f"{user}@{r.host}"
        where = (
            f"a terminal in your {site.transfer.workspace} workspace on {site.display_name}"
            if site.transfer.workspace
            else f"a terminal in a CPU workspace on {site.display_name}"
        )
        q = shlex.quote
        if src.kind == "remote":
            steps = [
                Step(
                    "you",
                    where,
                    "Go to where the copy should land",
                    f"mkdir -p {q(dst.path)} && cd {q(dst.path)}",
                ),
                Step(
                    "you",
                    where,
                    f"Copy it; type your {remote.remote} password when asked",
                    f"sftp -r {at}:{q(src.path)} .",
                ),
                Step(
                    "you",
                    where,
                    RESUME,
                    f"sftp {at} <<< {q(f'reget -r {src.path} {dst.path}')}",
                ),
            ]
        else:
            parent = posixpath.dirname(dst.path.rstrip("/")) or "/"
            steps = [
                Step(
                    "you",
                    where,
                    f"Copy it; type your {remote.remote} password when asked",
                    f"sftp {at} <<< {q(f'put -r {src.path} {parent}')}",
                ),
                Step(
                    "you",
                    where,
                    RESUME,
                    f"sftp {at} <<< {q(f'reput -r {src.path} {parent}')}",
                ),
            ]
        steps.append(
            Step(
                "you",
                where,
                "Suspend the workspace when the copy is done: it holds cores and memory",
            )
        )
        return steps


class InPodDownload(Route):
    name: ClassVar[str] = "in_pod_download"
    automatic: ClassVar[bool] = True
    about: ClassVar[str] = "a public file downloaded straight to the cluster in a free CPU job"

    def why_not(self, src: Endpoint, dst: Endpoint, site: SiteConfig) -> str | None:
        if src.kind == "url" and dst.kind == "cluster":
            return None
        return "it downloads an https:// file to the cluster's storage"

    def steps(
        self, src: Endpoint, dst: Endpoint, site: SiteConfig, options: dict[str, Any]
    ) -> list[Step]:
        target = self.target(src, dst)
        check = (
            f"check it against the publisher's sha256 {options['sha256'][:12]}..."
            if options.get("sha256")
            else "no checksum was given, so it can't be checked"
        )
        return [
            Step(
                "hpcnav",
                f"a free CPU job on {site.display_name}",
                f"Download {src.path} to {target}, then {check}; "
                "an existing file is never replaced",
            )
        ]

    @staticmethod
    def target(src: Endpoint, dst: Endpoint) -> str:
        if dst.path.endswith("/") or "." not in posixpath.basename(dst.path):
            name = posixpath.basename(src.path.split("?", 1)[0]) or "download"
            return posixpath.join(dst.path, name)
        return dst.path

    def run(
        self, adapter: SchedulerAdapter, plan: dict[str, Any], timeout: float
    ) -> dict[str, Any]:
        target = str(plan["target"])
        want = plan.get("sha256")
        q = shlex.quote
        part, bad = q(target + ".part"), q(target + ".mismatch")
        script = (
            f"set -u\nt={q(target)}\n"
            'if [ -e "$t" ]; then echo "[hpcnav] exists: $t is already there"; exit 5; fi\n'
            'mkdir -p "$(dirname "$t")" || exit 3\n'
            f"if command -v curl >/dev/null; then curl -fsSL --retry 3 -o {part} {q(plan['url'])}; "
            f"else wget -q -O {part} {q(plan['url'])}; fi || "
            '{ echo "[hpcnav] download failed"; exit 4; }\n'
            f"got=$(sha256sum {part} 2>/dev/null | cut -d' ' -f1)\n"
            f'[ -n "$got" ] || got=$(python3 -c "import hashlib,sys; '
            f"print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())\" {part})\n"
            f"size=$(wc -c < {part} | tr -d ' ')\n"
            'echo "[hpcnav] sha256 $got size $size"\n'
        )
        if want:
            script += (
                f'if [ "$got" = {q(want)} ]; then mv {part} "$t" && echo "[hpcnav] ok"; '
                f'else mv {part} {bad}; echo "[hpcnav] mismatch"; exit 6; fi\n'
            )
        else:
            script += f'mv {part} "$t" && echo "[hpcnav] ok (unchecked)"\n'
        result = adapter.run_throwaway_check(script, timeout, purpose="download")
        if result.timed_out:
            return {"state": "running", "job": result.name, "words": "still downloading"}
        words = result.output.strip().splitlines()[-1:] or [""]
        got = next(
            (
                ln.split()[2]
                for ln in result.output.splitlines()
                if ln.startswith("[hpcnav] sha256 ")
            ),
            None,
        )
        size = next(
            (
                int(ln.split()[4])
                for ln in result.output.splitlines()
                if ln.startswith("[hpcnav] sha256 ") and ln.split()[4].isdigit()
            ),
            None,
        )
        if result.exit_code == 0:
            return {
                "state": "done",
                "checksum": "match" if want else None,
                "sha256": got,
                "bytes": size,
            }
        if result.exit_code == 6:
            return {
                "state": "failed",
                "checksum": "mismatch",
                "sha256": got,
                "bytes": size,
                "words": f"its sha256 is {got}, not {want}: kept as {target}.mismatch",
            }
        raise MoveRefused(f"the download didn't work: {words[0][:300]}")


class Globus(Route):
    name: ClassVar[str] = "globus"
    about: ClassVar[str] = "a Globus transfer between collections, checksums checked by Globus"

    def why_not(self, src: Endpoint, dst: Endpoint, site: SiteConfig) -> str | None:
        ids = site.transfer.globus.collections
        names = [e.remote or e.kind for e in (src, dst)]
        missing = [n for n in names if n not in ids]
        if "url" in names:
            return "it moves between Globus collections, not from web addresses"
        if missing:
            return (
                f"it needs the Globus collection ids for {', '.join(missing)} "
                "(transfer.globus.collections in the site config)"
            )
        return None

    def steps(
        self, src: Endpoint, dst: Endpoint, site: SiteConfig, options: dict[str, Any]
    ) -> list[Step]:
        ids = site.transfer.globus.collections
        a, b = ids[src.remote or src.kind], ids[dst.remote or dst.kind]
        label = options.get("label") or "hpcnav"
        return [
            Step(
                "you",
                "a terminal on this computer",
                "Sign in to Globus once (your step)",
                "globus login",
            ),
            Step(
                "you",
                "a terminal on this computer, or the Globus web app",
                "Start the transfer; Globus checks the checksums",
                f"globus transfer {a}:{shlex.quote(src.path)} {b}:{shlex.quote(dst.path)} "
                f"--recursive --sync-level checksum --label {shlex.quote(label)}",
            ),
        ]

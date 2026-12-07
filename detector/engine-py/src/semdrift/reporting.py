"""Bounded Markdown summaries without raw samples or categorical values."""

import html

from .models import Report


def exit_code(report: Report, fail_on: str = "medium") -> int:
    if fail_on not in {"medium", "high"}:
        raise ValueError("fail_on must be medium or high")
    if report.status == "inconclusive":
        return 2
    return int(any(finding.severity == "high" or fail_on == "medium" for finding in report.findings))


def code(text: str) -> str:
    # Protect table structure, raw HTML and workflow-command line boundaries.
    if len(text) > 160:
        text = text[:160] + "... [truncated]"
    escaped = "".join(
        f"&#{ord(character)};" if character in "\\`*_{}[]()#+!@:\r\n|" else html.escape(character, quote=True)
        for character in text
    )
    return f"<code>{escaped}</code>"


def markdown(report: Report, fail_on: str = "medium") -> str:
    status = exit_code(report, fail_on)
    lines = [
        "## SemDrift",
        "",
        f"**Result: {report.status.upper()}** | **CI gate: {'PASS' if status == 0 else 'FAIL'}**",
        f"Boundary: {code(report.service)} / {code(report.operation)}",
        f"Samples: {report.baseline_samples} baseline / {report.candidate_samples} candidate. "
        f"Fail threshold: **{fail_on}**.",
        "",
    ]
    if report.status == "inconclusive":
        lines.append("Insufficient supported evidence: this is not a clean pass (exit 2).")
    elif report.status == "drift" and status == 0:
        lines.append("Drift was detected, but no finding meets the configured failure threshold.")
    elif report.status == "no_drift":
        lines.append("No drift detected by the configured checks; this does not prove semantic equivalence.")
    if report.findings:
        lines.extend(["", "| Severity | Rule | Paths | Adjusted p |", "|---|---|---|---:|"])
        findings = sorted(report.findings, key=lambda finding: (
            0 if finding.severity == "high" else 1, finding.adjusted_p_value, finding.rule, finding.paths,
        ))
        for finding in findings[:20]:
            paths = ", ".join(code(path) for path in finding.paths)
            lines.append(f"| {finding.severity} | {code(finding.rule)} | {paths} | {finding.adjusted_p_value:.6g} |")
        if len(findings) > 20:
            lines.extend(["", f"Showing 20 of {len(findings)} findings; see the JSON report for all checks."])
    if report.diagnostics:
        lines.extend(["", "**Diagnostics**"])
        lines.extend(f"- {code(message)}" for message in report.diagnostics[:10])
        if len(report.diagnostics) > 10:
            lines.append("- Additional diagnostics are available in the JSON report.")
    lines.extend(["", "Statistical evidence is not proof of a business-semantic violation.", ""])
    return "\n".join(lines)

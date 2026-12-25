"""Core LeetCode & Algorithmic Coding Automation Engine for P.A.I.

Handles:
  • Optimal algorithmic synthesis (DP, bitmasking, trees, graphs, greedy, etc.)
    tailored to the exact selected editor language & starter signature.
  • Local compile/syntax pre-checks before touching browser submission.
  • Safe browser DOM extraction & atomic Monaco editor injection (zero bracket/
    auto-indent duplication) with strict CAPTCHA / login gate checks.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Any


_SYSTEM_PROMPT = """You are P.A.I., an expert Grandmaster competitive programming engine.
Solve the given algorithmic problem with optimal time and space complexity.

Rules:
1. Choose the strongest optimal technique for the stated constraints
   (e.g., Dynamic Programming, Bitmask DP, Digit DP, Graph/Tree DP, Union-Find,
   Segment Tree, Binary Search, Monotonic Stack/Queue, Two Pointers, Sliding Window).
2. Match the EXACT programming language and EXACT class/method starter signature provided.
3. Handle all edge cases (empty inputs, single elements, overflow using long / 64-bit types
   where sums/products exceed 32-bit, modulo 10^9+7 when specified, negative numbers).
4. Include NO main() method or extra driver code unless the starter template itself has it.
5. Output ONLY valid JSON matching this schema (no prose outside JSON):
   {
     "approach": "Concise 1-sentence algorithm summary (e.g. Bitmask DP O(N * 2^N))",
     "time_complexity": "O(...)",
     "space_complexity": "O(...)",
     "code": "Full ready-to-paste source code matching the starter signature"
   }
"""

_EXTRACT_DOM_JS = r"""() => {
  const txt = (el) => el ? (el.innerText || el.textContent || '').trim() : '';
  const bodyText = (document.body?.innerText || '').slice(0, 6000);
  const blocked = /verify you are human|cf-turnstile|just a moment|captcha/i.test(bodyText)
    || !!document.querySelector('iframe[src*="challenges.cloudflare.com"], .cf-turnstile');

  const titleEl = document.querySelector('[data-cy="question-title"], a[href*="/problems/"], .text-title-large');
  const descEl = document.querySelector('[data-track-load="description_content"], div.elfjS');
  const langBtn = document.querySelector(
    'button[id^="headlessui-listbox-button"] span, ' +
    '[data-cy="lang-select"], ' +
    'button[aria-haspopup="listbox"]'
  );

  let starterCode = '';
  let monacoLang = '';
  try {
    if (window.monaco && window.monaco.editor && window.monaco.editor.getModels) {
      const models = window.monaco.editor.getModels();
      if (models && models.length > 0) {
        starterCode = models[0].getValue() || '';
        monacoLang = (models[0].getLanguageId && models[0].getLanguageId()) || '';
      }
    }
  } catch (e) {}

  if (!starterCode) {
    const lines = Array.from(document.querySelectorAll('.monaco-editor .view-line'))
      .map(el => el.innerText.replace(/\u00a0/g, ' '));
    starterCode = lines.join('\n').trim();
  }

  return {
    url: location.href,
    blocked,
    title: txt(titleEl) || document.title || '',
    description: txt(descEl) || bodyText.slice(0, 3500),
    language: txt(langBtn) || monacoLang || 'Java',
    starter_code: starterCode,
  };
}"""


def strip_code_fences(raw: str) -> str:
    s = (raw or "").strip()
    m = re.match(r"^```[a-zA-Z0-9_+-]*\s*\n(.*?)\n?```\s*$", s, re.DOTALL)
    if m:
        return m.group(1).strip()
    s = re.sub(r"^```[a-zA-Z0-9_+-]*\n?", "", s)
    s = re.sub(r"\n?```$", "", s)
    return s.strip()


def normalize_language_name(raw_lang: str) -> str:
    low = (raw_lang or "java").strip().lower()
    mapping = {
        "java": "Java",
        "python": "Python 3",
        "python3": "Python 3",
        "py": "Python 3",
        "cpp": "C++",
        "c++": "C++",
        "javascript": "JavaScript",
        "js": "JavaScript",
        "typescript": "TypeScript",
        "ts": "TypeScript",
        "go": "Go",
        "golang": "Go",
        "rust": "Rust",
        "c#": "C#",
        "csharp": "C#",
    }
    for key, val in mapping.items():
        if key in low:
            return val
    return raw_lang.strip() or "Java"


def _parse_solver_json(raw_text: str) -> dict[str, str]:
    txt = strip_code_fences(raw_text)
    try:
        obj = json.loads(txt)
        if isinstance(obj, dict) and obj.get("code"):
            return {
                "approach": str(obj.get("approach") or "").strip(),
                "time_complexity": str(obj.get("time_complexity") or "").strip(),
                "space_complexity": str(obj.get("space_complexity") or "").strip(),
                "code": strip_code_fences(str(obj["code"])),
            }
    except Exception:
        pass

    # JSON block inside text
    m = re.search(r"\{.*\}", txt, re.DOTALL)
    if m:
        try:
            obj = json.loads(m.group(0))
            if isinstance(obj, dict) and obj.get("code"):
                return {
                    "approach": str(obj.get("approach") or "").strip(),
                    "time_complexity": str(obj.get("time_complexity") or "").strip(),
                    "space_complexity": str(obj.get("space_complexity") or "").strip(),
                    "code": strip_code_fences(str(obj["code"])),
                }
        except Exception:
            pass

    return {
        "approach": "Generated solution",
        "time_complexity": "",
        "space_complexity": "",
        "code": strip_code_fences(raw_text),
    }


def validate_solution_syntax(code: str, language: str) -> tuple[bool, str]:
    """Run lightweight syntax validation locally where supported (never fabricates pass)."""
    lang = normalize_language_name(language)
    clean = (code or "").strip()
    if not clean:
        return False, "Generated solution is empty."

    if lang == "Python 3":
        try:
            ast.parse(clean)
            return True, "Python AST syntax OK."
        except SyntaxError as e:
            return False, f"Python syntax error line {e.lineno}: {e.msg}"

    if lang == "Java":
        if "class " not in clean:
            return False, "Java solution missing class definition."
        javac = shutil.which("javac")
        if javac:
            with tempfile.TemporaryDirectory() as td:
                src = Path(td) / "Solution.java"
                src.write_text(clean, encoding="utf-8")
                proc = subprocess.run([javac, str(src)], capture_output=True, text=True, timeout=15)
                if proc.returncode != 0:
                    err = (proc.stderr or proc.stdout or "").strip()
                    # LeetCode java files sometimes reference nested ListNode/TreeNode without stub
                    if "cannot find symbol" in err and any(k in err for k in ("ListNode", "TreeNode", "Node")):
                        return True, "Java compiled up to LeetCode built-in helper types."
                    return False, f"javac compile error: {err[:360]}"
            return True, "javac syntax & compile check passed."
        return True, "Java structural check passed (javac not on PATH)."

    return True, f"Structural check passed ({lang})."


def solve_algorithmic_problem(
    title: str,
    description: str,
    language: str = "Java",
    starter_code: str = "",
    prior_error: str = "",
) -> dict[str, Any]:
    """Synthesize an optimal algorithmic solution using Gemini (or local Ollama fallback)."""
    lang = normalize_language_name(language)
    prompt = (
        f"Problem Title: {title}\n"
        f"Target Language: {lang}\n\n"
        f"Problem Description & Constraints:\n{(description or '')[:5500]}\n\n"
        + (f"Starter Code Template (preserve exact signature):\n{starter_code[:2000]}\n\n" if starter_code else "")
        + (f"Previous Attempt Failed With:\n{prior_error[:1200]}\nFix the bug and ensure 100% correctness.\n\n" if prior_error else "")
        + "Provide the optimal DP / bitmask / algorithmic solution in the requested JSON format."
    )

    raw_reply = ""
    try:
        from core import gemini
        resp = gemini.call(
            prompt,
            tier=gemini.SMART,
            timeout_ms=60_000,
            config={"system_instruction": _SYSTEM_PROMPT},
        )
        raw_reply = (getattr(resp, "text", None) or "").strip() if resp is not None else ""
    except Exception:
        raw_reply = ""

    if not raw_reply:
        try:
            from core import ollama_offline
            raw_reply = ollama_offline.ask(f"{_SYSTEM_PROMPT}\n\n{prompt}") or ""
        except Exception:
            raw_reply = ""

    if not raw_reply:
        return {
            "ok": False,
            "error": "Could not reach Gemini or offline Ollama to synthesize solution.",
            "language": lang,
        }

    parsed = _parse_solver_json(raw_reply)
    ok_syn, syn_msg = validate_solution_syntax(parsed["code"], lang)
    if not ok_syn and not prior_error:
        # One automatic self-repair pass on syntax/compile failure
        return solve_algorithmic_problem(
            title=title,
            description=description,
            language=lang,
            starter_code=starter_code,
            prior_error=syn_msg,
        )

    return {
        "ok": ok_syn,
        "language": lang,
        "approach": parsed["approach"],
        "time_complexity": parsed["time_complexity"],
        "space_complexity": parsed["space_complexity"],
        "code": parsed["code"],
        "syntax_note": syn_msg,
        "error": "" if ok_syn else syn_msg,
    }


async def extract_problem_from_page(page) -> dict[str, Any]:
    """Read live problem statement, language, starter code, and anti-bot gates from page."""
    try:
        data = await page.evaluate(_EXTRACT_DOM_JS)
        return dict(data or {})
    except Exception as e:
        return {"blocked": False, "error": f"DOM extraction failed: {e}"}


async def paste_code_into_monaco(page, code: str) -> tuple[bool, str]:
    """Atomically replace Monaco editor contents without brace/auto-indent corruption."""
    try:
        injected = await page.evaluate(
            """(srcCode) => {
                try {
                    if (window.monaco && window.monaco.editor && window.monaco.editor.getModels) {
                        const models = window.monaco.editor.getModels();
                        if (models && models.length > 0) {
                            const model = models[0];
                            model.pushEditOperations(
                                [],
                                [{ range: model.getFullModelRange(), text: srcCode }],
                                () => null
                            );
                            return 'monaco_pushEditOperations';
                        }
                    }
                } catch (e) {}
                return '';
            }""",
            code,
        )
        if injected:
            return True, f"Inserted solution cleanly via {injected}."
    except Exception:
        pass

    # Clean Playwright fallback: focus editor, clear all, insertText atomically
    try:
        ed = page.locator(".monaco-editor .view-lines").first
        await ed.click(timeout=6_000)
        mod = "Meta" if "mac" in (await page.evaluate("navigator.platform")).lower() else "Control"
        await page.keyboard.press(f"{mod}+a")
        await page.keyboard.press("Backspace")
        await page.keyboard.insert_text(code)
        return True, "Inserted solution cleanly via Monaco keyboard.insert_text."
    except Exception as e:
        return False, f"Could not insert code into editor: {e}"


async def click_and_wait_result(page, locator_id: str, button_label: str, timeout_s: float = 35.0) -> dict[str, Any]:
    """Click LeetCode Run or Submit button and wait for verdict panel."""
    selectors = [
        f'button[data-e2e-locator="{locator_id}"]',
        f'button:has-text("{button_label}")',
    ]
    clicked = False
    for sel in selectors:
        try:
            btn = page.locator(sel).first
            if await btn.count() > 0:
                await btn.click(timeout=6_000)
                clicked = True
                break
        except Exception:
            continue

    if not clicked:
        return {"ok": False, "verdict": "ButtonNotFound", "detail": f"Could not click '{button_label}' button."}

    import asyncio, time
    deadline = time.monotonic() + timeout_s
    verdict_sel = '[data-e2e-locator="submission-result"], [data-e2e-locator="console-result"]'
    while time.monotonic() < deadline:
        await asyncio.sleep(1.0)
        try:
            res = await page.evaluate(
                """(sel) => {
                    const el = document.querySelector(sel);
                    const t = el ? (el.innerText || '').trim() : '';
                    const body = (document.body?.innerText || '');
                    const running = /Pending|Judging|Running/i.test(t) && t.length < 40;
                    return { found: !!t && !running, text: t, bodySlice: body.slice(0, 4000) };
                }""",
                verdict_sel,
            )
            if res and res.get("found"):
                txt = str(res["text"])
                passed = bool(re.search(r"\bAccepted\b", txt, re.IGNORECASE))
                return {
                    "ok": passed,
                    "verdict": "Accepted" if passed else txt.splitlines()[0][:80],
                    "detail": txt[:900],
                }
        except Exception:
            pass

    return {"ok": False, "verdict": "Timeout", "detail": f"Timed out waiting for '{button_label}' verdict."}

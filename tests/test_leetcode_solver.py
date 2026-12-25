"""Automated tests for P.A.I. LeetCode Solver & Monaco Editor browser automation."""
from __future__ import annotations

import asyncio
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

_PAI_DIR = Path(__file__).resolve().parent.parent
if str(_PAI_DIR) not in sys.path:
    sys.path.insert(0, str(_PAI_DIR))

from core import leetcode_engine as le
from core.action_loader import discover_actions


class TestLeetCodeEngineUnit(unittest.TestCase):
    def test_language_normalization_and_syntax_checks(self):
        self.assertEqual(le.normalize_language_name("java"), "Java")
        self.assertEqual(le.normalize_language_name("Python3"), "Python 3")
        self.assertEqual(le.normalize_language_name("c++"), "C++")

        ok_py, _ = le.validate_solution_syntax("class Solution:\n    def solve(self, n: int) -> int:\n        return n", "Python 3")
        self.assertTrue(ok_py)
        bad_py, msg = le.validate_solution_syntax("class Solution:\n    def broken(:", "Python 3")
        self.assertFalse(bad_py)
        self.assertIn("syntax", msg.lower())

        ok_java, _ = le.validate_solution_syntax("class Solution { public int minCost(int[] a) { return 0; } }", "Java")
        self.assertTrue(ok_java)

    def test_solver_self_repairs_syntax_with_mock_gemini(self):
        calls = []

        def fake_call(prompt, tier=None, timeout_ms=None, config=None):
            calls.append(prompt)
            if len(calls) == 1:
                return types.SimpleNamespace(
                    text='{"approach":"broken","time_complexity":"O(n)","space_complexity":"O(1)","code":"class Solution:\\n def bad(:"}'
                )
            return types.SimpleNamespace(
                text='```json\n{"approach":"Bitmask DP over subsets","time_complexity":"O(N * 2^N)","space_complexity":"O(2^N)","code":"class Solution:\\n    def count(self, n: int) -> int:\\n        dp = [0] * (1 << n)\\n        return dp[-1]"}\n```'
            )

        with patch("core.gemini.call", side_effect=fake_call):
            sol = le.solve_algorithmic_problem(
                title="1986. Minimum Number of Work Sessions",
                description="Use DP + bitmasking.",
                language="Python 3",
                starter_code="class Solution:\n    def count(self, n: int) -> int:",
            )
        self.assertTrue(sol["ok"])
        self.assertEqual(len(calls), 2)
        self.assertIn("Bitmask DP", sol["approach"])
        self.assertIn("1 << n", sol["code"])

    def test_action_loader_discovers_leetcode_solver(self):
        reg = discover_actions(_PAI_DIR / "actions")
        self.assertTrue(reg.has("leetcode_solver"))


class TestPlaywrightMonacoIntegration(unittest.TestCase):
    def test_extract_paste_run_submit_and_captcha_guard(self):
        from playwright.async_api import async_playwright

        sample_html = """<!DOCTYPE html>
        <html><body>
          <div data-cy="question-title">1349. Maximum Students Taking Exam</div>
          <div data-track-load="description_content">Given seats grid m x n, maximize students using bitmask DP.</div>
          <button id="headlessui-listbox-button-lang"><span>Java</span></button>
          <div class="monaco-editor"><div class="view-lines">class Solution { starter }</div></div>
          <button data-e2e-locator="console-run-button" onclick="window._runClicked=true; document.getElementById('res').innerText='Accepted\\nCase 1 passed';">Run</button>
          <button data-e2e-locator="console-submit-button" onclick="window._submitClicked=true; document.getElementById('res').innerText='Accepted\\nRuntime: 2 ms';">Submit</button>
          <div id="res" data-e2e-locator="submission-result"></div>
          <script>
            window._monacoText = "class Solution { public int maxStudents(char[][] seats) { return 0; } }";
            window.monaco = {
              editor: {
                getModels: () => [{
                  getValue: () => window._monacoText,
                  getLanguageId: () => 'java',
                  getFullModelRange: () => ({ startLineNumber: 1, endLineNumber: 1 }),
                  pushEditOperations: (_a, edits) => { window._monacoText = edits[0].text; }
                }]
              }
            };
          </script>
        </body></html>"""

        blocked_html = """<!DOCTYPE html>
        <html><body>
          <div>Just a moment... Verify you are human</div>
          <div class="cf-turnstile"></div>
        </body></html>"""

        async def _run():
            async with async_playwright() as pw:
                browser = await pw.chromium.launch()
                page = await browser.new_page()
                await page.set_content(sample_html)

                meta = await le.extract_problem_from_page(page)
                self.assertFalse(meta["blocked"])
                self.assertIn("Maximum Students", meta["title"])
                self.assertEqual(meta["language"], "Java")
                self.assertIn("maxStudents", meta["starter_code"])

                java_dp = "class Solution { public int maxStudents(char[][] s) { return 4; } }"
                ok_p, _ = await le.paste_code_into_monaco(page, java_dp)
                self.assertTrue(ok_p)
                cur_val = await page.evaluate("window._monacoText")
                self.assertEqual(cur_val, java_dp)

                r_res = await le.click_and_wait_result(page, "console-run-button", "Run", timeout_s=5.0)
                self.assertTrue(r_res["ok"])
                self.assertEqual(r_res["verdict"], "Accepted")

                s_res = await le.click_and_wait_result(page, "console-submit-button", "Submit", timeout_s=5.0)
                self.assertTrue(s_res["ok"])
                self.assertTrue(await page.evaluate("window._runClicked && window._submitClicked"))

                # Captcha gate check
                await page.set_content(blocked_html)
                meta_blk = await le.extract_problem_from_page(page)
                self.assertTrue(meta_blk["blocked"])
                await browser.close()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()

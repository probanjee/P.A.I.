"""Automated LeetCode Solver & Browser Element Interaction Action for P.A.I."""
from __future__ import annotations

from core import leetcode_engine as le


def _attach_page_coro(url: str = "", cdp_url: str = "", browser: str = ""):
    """Select active page via CDP (if provided) or browser_control._registry."""
    async def _get():
        if cdp_url:
            from playwright.async_api import async_playwright
            pw = await async_playwright().start()
            br = await pw.chromium.connect_over_cdp(cdp_url)
            ctx = br.contexts[0] if br.contexts else None
            if ctx is None:
                raise RuntimeError("No open browser context found over CDP.")
            pages = ctx.pages
            target = None
            for p in pages:
                if "leetcode.com/problems" in (p.url or ""):
                    target = p
                    break
            if target is None:
                target = pages[0] if pages else await ctx.new_page()
            if url and url not in (target.url or ""):
                await target.goto(url, wait_until="domcontentloaded", timeout=30_000)
            return target, pw
        return None, None
    return _get


def leetcode_solver(
    parameters: dict,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    params = parameters or {}
    action = str(params.get("action") or "solve_and_submit").strip().lower()
    url = str(params.get("url") or "").strip()
    language = str(params.get("language") or "").strip()
    title = str(params.get("title") or "").strip()
    description = str(params.get("description") or "").strip()
    starter_code = str(params.get("starter_code") or "").strip()
    cdp_url = str(params.get("cdp_url") or "").strip()
    browser = str(params.get("browser") or "chrome").strip().lower()
    run_first = bool(params.get("run_first", True))
    auto_submit = bool(params.get("auto_submit", True))

    if player:
        player.write_log(f"SYS: LeetCode Solver [{action}]...")

    # Offline / pure algorithmic solve mode (no browser needed)
    if action == "solve_only":
        if not description and not title:
            return "Provide a problem title or description for solve_only."
        sol = le.solve_algorithmic_problem(
            title=title or "LeetCode Problem",
            description=description or title,
            language=language or "Java",
            starter_code=starter_code,
        )
        if not sol.get("ok"):
            return f"Could not solve problem cleanly: {sol.get('error')}"
        report = (
            f"Approach: {sol['approach']}\n"
            f"Time: {sol['time_complexity']}  |  Space: {sol['space_complexity']}\n\n"
            f"{sol['code']}"
        )
        if player and hasattr(player, "show_content"):
            player.show_content(f"LEETCODE — {sol['language'].upper()}", report)
        return report

    # Interactive Browser flow (extract -> solve -> Monaco inject -> Run -> Submit)
    from actions import browser_control as bc

    async def _browser_pipeline(page):
        if url and url not in (page.url or ""):
            await page.goto(url, wait_until="domcontentloaded", timeout=30_000)

        meta = await le.extract_problem_from_page(page)
        if meta.get("blocked"):
            return (
                "BLOCKED: CAPTCHA / Cloudflare Turnstile or login verification is active on this LeetCode page. "
                "Please complete verification manually in your browser and try again."
            )
        if meta.get("error"):
            return f"Could not inspect problem page: {meta['error']}"

        prob_title = title or meta.get("title") or "LeetCode Problem"
        prob_desc = description or meta.get("description") or ""
        if not prob_desc or ("leetcode.com/problems/" not in (meta.get("url") or "") and not description):
            return (
                f"Active page does not look like an open LeetCode problem ({meta.get('url')}). "
                "Open a LeetCode problem URL or pass url='https://leetcode.com/problems/...'."
            )

        target_lang = language or meta.get("language") or "Java"
        starter = starter_code or meta.get("starter_code") or ""

        if action == "inspect":
            return (
                f"Problem: {prob_title}\nLanguage: {target_lang}\nURL: {meta.get('url')}\n"
                f"Starter length: {len(starter)} chars\nPreview:\n{prob_desc[:600]}"
            )

        sol = le.solve_algorithmic_problem(
            title=prob_title,
            description=prob_desc,
            language=target_lang,
            starter_code=starter,
        )
        if not sol.get("ok"):
            return f"Solution synthesis failed: {sol.get('error')}"

        ok_paste, paste_msg = await le.paste_code_into_monaco(page, sol["code"])
        if not ok_paste:
            return paste_msg

        if action == "paste_only":
            return (
                f"{paste_msg} Approach: {sol['approach']} "
                f"({sol['time_complexity']} / {sol['space_complexity']}). Ready for review."
            )

        run_summary = ""
        if run_first:
            run_res = await le.click_and_wait_result(page, "console-run-button", "Run", timeout_s=35.0)
            run_summary = f"Run verdict: {run_res['verdict']}."
            if not run_res["ok"]:
                # One automated self-correction attempt on failed sample testcase/compile error
                sol2 = le.solve_algorithmic_problem(
                    title=prob_title,
                    description=prob_desc,
                    language=target_lang,
                    starter_code=starter,
                    prior_error=run_res.get("detail") or run_res.get("verdict") or "Sample case failed",
                )
                if sol2.get("ok"):
                    await le.paste_code_into_monaco(page, sol2["code"])
                    run_res = await le.click_and_wait_result(page, "console-run-button", "Run", timeout_s=35.0)
                    sol = sol2
                    run_summary = f"Retry Run verdict: {run_res['verdict']}."
                if not run_res["ok"]:
                    return (
                        f"{run_summary} Sample cases did not pass cleanly — did NOT click Submit.\n"
                        f"Detail: {run_res.get('detail', '')[:300]}"
                    )

        if not auto_submit:
            return (
                f"Solution pasted and verified ({run_summary}). Waiting for your approval to Submit. "
                f"Approach: {sol['approach']}."
            )

        sub_res = await le.click_and_wait_result(page, "console-submit-button", "Submit", timeout_s=45.0)
        return (
            f"Submitted {sol['language']} solution for '{prob_title}' "
            f"[{sol['approach']} · {sol['time_complexity']}]. "
            f"{run_summary} Submit Verdict: {sub_res['verdict']}."
        )

    try:
        if cdp_url:
            import asyncio

            async def _cdp_run():
                pw = None
                try:
                    page, pw = await _attach_page_coro(url=url, cdp_url=cdp_url, browser=browser)()
                    return await _browser_pipeline(page)
                finally:
                    if pw is not None:
                        await pw.stop()

            return asyncio.run(_cdp_run())

        sess = bc._registry.get(browser)

        async def _sess_run():
            page = await sess._get_page()
            return await _browser_pipeline(page)

        return sess.run(_sess_run(), timeout=140)
    except Exception as e:
        return f"LeetCode solver error: {e}"


TOOL = {
    "name": "leetcode_solver",
    "version": "1.0.0",
    "security_tier": "creator",
    "description": (
        "Automated LeetCode & competitive programming browser solver. Reads the open problem page, "
        "matches the active editor language (Java, Python 3, C++, etc.), synthesizes an optimal DP / bitmask / "
        "algorithmic solution, pastes it atomically into the Monaco editor, runs sample cases, and clicks Submit."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["solve_and_submit", "solve_only", "paste_only", "inspect"],
                "description": "Operation mode (default: solve_and_submit).",
            },
            "url": {
                "type": "STRING",
                "description": "Optional LeetCode problem URL to open before solving.",
            },
            "language": {
                "type": "STRING",
                "description": "Optional override language (leave empty to match editor language).",
            },
            "title": {
                "type": "STRING",
                "description": "Problem title (used by solve_only).",
            },
            "description": {
                "type": "STRING",
                "description": "Problem description text (used by solve_only).",
            },
            "starter_code": {
                "type": "STRING",
                "description": "Starter signature template (optional).",
            },
            "browser": {
                "type": "STRING",
                "description": "Browser profile name (default: chrome).",
            },
            "cdp_url": {
                "type": "STRING",
                "description": "Optional Chrome remote debugging CDP URL (e.g. http://127.0.0.1:9222).",
            },
            "run_first": {
                "type": "BOOLEAN",
                "description": "Run sample testcases before clicking Submit (default: true).",
            },
            "auto_submit": {
                "type": "BOOLEAN",
                "description": "Click Submit automatically when sample tests pass (default: true).",
            },
        },
        "required": [],
    },
    "handler": leetcode_solver,
}

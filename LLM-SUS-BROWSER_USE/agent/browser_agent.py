from playwright.sync_api import sync_playwright, TimeoutError
import time
import os
import re
import json
from datetime import datetime


class BrowserAgent:
    def __init__(self, headless=False, user_data_dir="pw_profile"):
        self.playwright = sync_playwright().start()

        self.user_data_dir = user_data_dir
        os.makedirs(self.user_data_dir, exist_ok=True)

        # Persistent context reduces bot checks by keeping cookies/session
        self.context = self.playwright.chromium.launch_persistent_context(
            user_data_dir=self.user_data_dir,
            headless=headless,
            viewport={"width": 1366, "height": 768},
            locale="en-US",
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/122.0.0.0 Safari/537.36"
            ),
        )

        self.page = self.context.pages[0] if self.context.pages else self.context.new_page()
        self.page.set_default_timeout(30000)

    # -----------------------
    # INTERNAL HELPERS
    # -----------------------
    def _now_ts(self):
        return datetime.now().strftime("%Y%m%d_%H%M%S")

    def _wait_stable(self):
        try:
            self.page.wait_for_load_state("domcontentloaded", timeout=30000)
        except TimeoutError:
            pass
        try:
            self.page.wait_for_load_state("networkidle", timeout=12000)
        except TimeoutError:
            pass

    def _looks_like_captcha(self):
        url = (self.page.url or "").lower()
        try:
            html = self.page.content().lower()
        except Exception:
            html = ""

        keywords = [
            "captcha",
            "robot check",
            "/errors/validatecaptcha",
            "validatecaptcha",
            "enter the characters you see",
            "type the characters",
            "not a robot",
        ]

        if any(k in url for k in keywords):
            return True
        if any(k in html for k in keywords):
            return True

        try:
            if self.page.locator("input#captchacharacters").count() > 0:
                return True
        except Exception:
            pass

        return False

    def _handle_captcha_if_present(self, log, wait_seconds=240):
        if not self._looks_like_captcha():
            return False

        log.append("⚠️ CAPTCHA detected. Waiting for manual solve...")
        print("\n⚠️ CAPTCHA detected.")
        print(f"Solve it manually in the opened browser. Waiting up to {wait_seconds}s...\n")

        start = time.time()
        while time.time() - start < wait_seconds:
            time.sleep(2)
            if not self._looks_like_captcha():
                log.append("✅ CAPTCHA cleared manually.")
                print("✅ CAPTCHA cleared.\n")
                return True

        log.append("❌ CAPTCHA not cleared in time.")
        print("❌ CAPTCHA not cleared in time.\n")
        return False

    def _safe_click_locator(self, locator, log, label="click", timeout=8000, retries=2):
        """
        Robust click:
        - wait attached
        - scroll into view
        - normal click -> force click -> JS click fallback
        """
        last_err = None
        for attempt in range(1, retries + 1):
            try:
                locator.wait_for(state="attached", timeout=timeout)
                try:
                    locator.scroll_into_view_if_needed(timeout=timeout)
                except Exception:
                    pass

                try:
                    locator.click(timeout=timeout)
                except Exception:
                    try:
                        locator.click(timeout=timeout, force=True)
                    except Exception:
                        # JS click fallback
                        try:
                            locator.evaluate("el => el.click()")
                        except Exception:
                            raise

                log.append(f"Clicked: {label}")
                return True
            except Exception as e:
                last_err = e
                log.append(f"Click failed ({label}) attempt {attempt}/{retries}: {type(e).__name__}")
                time.sleep(0.6)

        log.append(f"Click окончательно failed: {label} | last_error={type(last_err).__name__}")
        return False

    def _dismiss_popups(self, log):
        # Best-effort popup dismissal; safe to call often
        candidates = [
            ("#sp-cc-accept", "Cookie accept (sp-cc-accept)"),
            ("input#sp-cc-accept", "Cookie accept input"),
            ("text=Accept Cookies", "Accept Cookies"),
            ("text=Accept", "Accept"),
            ("[data-action='a-popover-close']", "a-popover-close"),
            (".a-button-close", "a-button-close"),
            ("button[aria-label='Close']", "Close aria-label"),
            ("text=Continue shopping", "Continue shopping"),
        ]

        for _ in range(2):
            for sel, label in candidates:
                try:
                    loc = self.page.locator(sel).first
                    if loc.count() > 0:
                        self._safe_click_locator(loc, log, label=label, timeout=2500, retries=1)
                except Exception:
                    pass
            time.sleep(0.3)

    def _is_smart_wagon(self):
        return "/cart/smart-wagon" in (self.page.url or "").lower()

    def _is_cart_page(self):
        url = (self.page.url or "").lower()
        if "/cart" in url or "/gp/cart" in url:
            return True
        try:
            if self.page.locator("#sc-active-cart").count() > 0:
                return True
            if self.page.locator("div.sc-list-item").count() > 0:
                return True
        except Exception:
            pass
        return False

    def _leave_smart_wagon_to_cart(self, log):
        self._wait_stable()
        self._dismiss_popups(log)

        candidates = [
            "#sw-gtc",
            "text=Go to Cart",
            "text=Go to cart",
            'a[href*="/gp/cart/view.html"]',
        ]

        for sel in candidates:
            try:
                loc = self.page.locator(sel).first
                if loc.count() > 0:
                    if self._safe_click_locator(loc, log, label=f"Go to Cart ({sel})", timeout=8000, retries=2):
                        self._wait_stable()
                        return True
            except Exception:
                continue

        # Fallback hard navigate
        try:
            log.append("Fallback: navigating directly to /gp/cart/view.html")
            self.page.goto("https://www.amazon.com/gp/cart/view.html?ref_=nav_cart")
            self._wait_stable()
            return True
        except Exception as e:
            log.append(f"Failed to navigate to cart: {type(e).__name__}")
            return False

    def _select_variants_if_needed(self, log):
        """
        Best-effort variant selection.
        Some products require selecting size/color/etc before add-to-cart becomes enabled.
        """
        option_selectors = [
            "#twister .a-button-text",
            "#twister .a-button",
            "li[role='radio']",
            "li.a-dropdown-item",
        ]
        for sel in option_selectors:
            try:
                loc = self.page.locator(sel)
                n = loc.count()
                if n == 0:
                    continue
                for i in range(min(n, 8)):
                    btn = loc.nth(i)
                    try:
                        if btn.is_visible():
                            btn.scroll_into_view_if_needed(timeout=4000)
                            btn.click(timeout=4000)
                            log.append(f"Variant selection click: {sel} (index {i})")
                            time.sleep(0.6)
                            return True
                    except Exception:
                        continue
            except Exception:
                continue
        return False

    def _has_add_to_cart_or_buy_now(self):
        """
        Lightweight check whether this product page looks purchasable.
        """
        try:
            if self.page.get_by_role("button", name=re.compile(r"add to cart", re.I)).count() > 0:
                return True
        except Exception:
            pass

        for sel in [
            "#add-to-cart-button",
            "input#add-to-cart-button",
            "button#add-to-cart-button",
            'input[name="submit.add-to-cart"]',
        ]:
            try:
                if self.page.locator(sel).count() > 0:
                    return True
            except Exception:
                pass

        try:
            if self.page.get_by_role("button", name=re.compile(r"buy now", re.I)).count() > 0:
                return True
        except Exception:
            pass

        # “See All Buying Options” means there are offers but not direct add-to-cart button
        try:
            if self.page.get_by_role("link", name=re.compile(r"see all buying options", re.I)).count() > 0:
                return True
            if self.page.get_by_role("button", name=re.compile(r"see all buying options", re.I)).count() > 0:
                return True
        except Exception:
            pass

        return False

    def _try_open_buying_options(self, log):
        """
        Some product pages hide add-to-cart behind "See All Buying Options".
        """
        candidates = [
            ("a:has-text('See All Buying Options')", "See All Buying Options (a)"),
            ("button:has-text('See All Buying Options')", "See All Buying Options (button)"),
            ("text=See All Buying Options", "See All Buying Options (text)"),
        ]
        for sel, label in candidates:
            try:
                loc = self.page.locator(sel).first
                if loc.count() > 0 and loc.is_visible():
                    if self._safe_click_locator(loc, log, label=label, timeout=12000, retries=2):
                        self._wait_stable()
                        self._dismiss_popups(log)
                        return True
            except Exception:
                continue
        return False

    def _click_add_to_cart_robust(self, log):
        """
        Click add-to-cart (or buy-now) robustly.
        Also detect success even if click throws (Amazon often changes URL/cart silently).
        """
        self._wait_stable()
        self._dismiss_popups(log)

        # Some pages require variants
        self._select_variants_if_needed(log)
        self._wait_stable()
        self._dismiss_popups(log)

        url_before = self.page.url

        # Sometimes need to open buying options first
        self._try_open_buying_options(log)
        self._wait_stable()
        self._dismiss_popups(log)

        # 1) Role-based Add to Cart
        try:
            btns = self.page.get_by_role("button", name=re.compile(r"add to cart", re.I))
            for i in range(min(btns.count(), 8)):
                b = btns.nth(i)
                try:
                    if b.is_visible():
                        if self._safe_click_locator(b, log, label=f"Add to Cart (role index {i})", timeout=15000, retries=2):
                            self._wait_stable()
                            if self._is_cart_page() or self._is_smart_wagon():
                                return True
                            if self.page.url != url_before:
                                return True
                except Exception:
                    continue
        except Exception:
            pass

        # 2) Known IDs / inputs / names
        css_candidates = [
            "#add-to-cart-button",
            "input#add-to-cart-button",
            "button#add-to-cart-button",
            'input[name="submit.add-to-cart"]',
            "form#addToCart input[type='submit']",
        ]
        for sel in css_candidates:
            try:
                loc = self.page.locator(sel)
                n = loc.count()
                if n == 0:
                    continue
                for i in range(min(n, 8)):
                    el = loc.nth(i)
                    try:
                        if el.is_visible():
                            if self._safe_click_locator(el, log, label=f"Add to Cart ({sel} idx {i})", timeout=15000, retries=2):
                                self._wait_stable()
                                if self._is_cart_page() or self._is_smart_wagon():
                                    return True
                                if self.page.url != url_before:
                                    return True
                    except Exception:
                        continue
            except Exception:
                continue

        # 3) Text fallback (sometimes it’s not role=button)
        text_candidates = [
            "text=Add to Cart",
            "text=Add to cart",
        ]
        for sel in text_candidates:
            try:
                loc = self.page.locator(sel).first
                if loc.count() > 0 and loc.is_visible():
                    if self._safe_click_locator(loc, log, label=f"Add to Cart ({sel})", timeout=15000, retries=2):
                        self._wait_stable()
                        if self._is_cart_page() or self._is_smart_wagon():
                            return True
                        if self.page.url != url_before:
                            return True
            except Exception:
                continue

        # 4) Buy Now fallback (if task allows)
        try:
            buy = self.page.get_by_role("button", name=re.compile(r"buy now", re.I))
            for i in range(min(buy.count(), 5)):
                b = buy.nth(i)
                if b.is_visible():
                    if self._safe_click_locator(b, log, label=f"Buy Now (role index {i})", timeout=15000, retries=1):
                        self._wait_stable()
                        if self.page.url != url_before:
                            return True
        except Exception:
            pass

        # If URL silently changed to cart/smart-wagon despite errors, treat success
        if self._is_cart_page() or self._is_smart_wagon():
            log.append("Detected cart URL/state after click attempts (treating as success).")
            return True

        return False

    def _open_first_working_search_result(self, log, max_tries=8):
        """
        Iterate search results until we find a product page that looks purchasable.
        This solves your “only some products work” problem by avoiding pages with missing/blocked cart actions.
        """
        # Wait for results
        markers = ['div[data-component-type="s-search-result"]', "#search", 'a[href*="/dp/"]']
        for m in markers:
            try:
                self.page.wait_for_selector(m, timeout=20000)
                break
            except TimeoutError:
                continue
        else:
            log.append("❌ No search-results markers appeared.")
            return False

        # Prefer real search-result H2 links
        result_link_sel = 'div[data-component-type="s-search-result"] h2 a'
        fallback_sel = 'a.a-link-normal.s-no-outline'

        loc = self.page.locator(result_link_sel)
        if loc.count() == 0:
            loc = self.page.locator(fallback_sel)

        count = loc.count()
        if count == 0:
            log.append("❌ No clickable result links found.")
            return False

        tries = min(count, max_tries)
        for i in range(tries):
            try:
                link = loc.nth(i)
                if not link.is_visible():
                    continue

                link.scroll_into_view_if_needed(timeout=8000)

                # Open product
                link.click(timeout=8000)
                self._wait_stable()
                self._dismiss_popups(log)

                log.append(f"Opened product page using selector: {result_link_sel if loc else fallback_sel} (index {i})")

                # If this product page doesn’t look purchasable, go back and try next
                if self._has_add_to_cart_or_buy_now():
                    return True

                log.append("Product page lacks purchasable controls (add-to-cart/buy-now/buying-options). Trying next result...")
                try:
                    self.page.go_back()
                    self._wait_stable()
                except Exception:
                    # Hard fallback: re-run search page URL if back fails
                    pass
            except Exception as e:
                log.append(f"Failed opening result index {i}: {type(e).__name__}")
                # Try to recover to search results
                try:
                    self.page.go_back()
                    self._wait_stable()
                except Exception:
                    pass
                continue

        log.append("❌ Tried multiple results but none looked purchasable.")
        return False

    def _save_text(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def _save_json(self, path, obj):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)

    def _save_step_screenshot(self, evidence_dir, step_num, step_name, log):
        fn = f"step_{step_num:02d}_{step_name}.png"
        path = os.path.join(evidence_dir, fn)
        try:
            os.makedirs(evidence_dir, exist_ok=True)
            self.page.screenshot(path=path, full_page=True)
            log.append(f"📸 Evidence screenshot: {fn}")
            return fn
        except Exception as e:
            log.append(f"Failed evidence screenshot ({fn}): {type(e).__name__}")
            return None

    # -----------------------
    # MAIN: SINGLE RUN + RICH EVIDENCE
    # -----------------------
    def run_task_with_evidence(
        self,
        url,
        evidence_dir,
        search_query="dell inspiron 15 3520 laptop",
        captcha_wait_seconds=240,
        max_result_tries=8,
    ):
        """
        Runs the browser task ONCE and produces a reproducible evidence pack:
          - evidence/step_XX_*.png
          - evidence/trace_summary.json
          - evidence/agent_log.txt
          - evidence/last_url.txt
        """
        start_time = time.time()
        log = []
        steps = []
        captcha_happened = False
        manual_intervention = False

        def step_record(name, ok, t0):
            steps.append({
                "name": name,
                "ok": bool(ok),
                "duration_sec": round(time.time() - t0, 3),
                "url": self.page.url,
                "title": (self.page.title() if self.page else None)
            })

        # STEP 01: open homepage
        t0 = time.time()
        self.page.goto(url)
        self._wait_stable()
        log.append("Opened Amazon homepage")
        self._dismiss_popups(log)
        self._save_step_screenshot(evidence_dir, 1, "home", log)
        step_record("open_homepage", True, t0)

        # CAPTCHA check
        if self._looks_like_captcha():
            captcha_happened = True
            ok = self._handle_captcha_if_present(log, wait_seconds=captcha_wait_seconds)
            manual_intervention = manual_intervention or ok
            step_record("captcha_homepage", ok, time.time())

        # STEP 02: search
        t0 = time.time()
        try:
            self.page.wait_for_selector("#twotabsearchtextbox", timeout=30000)
            self.page.fill("#twotabsearchtextbox", search_query)
            self.page.press("#twotabsearchtextbox", "Enter")
            log.append("Performed product search")
            self._wait_stable()
            self._dismiss_popups(log)
            self._save_step_screenshot(evidence_dir, 2, "search_results", log)
            step_record("search", True, t0)
        except TimeoutError:
            log.append("❌ Search box not found (#twotabsearchtextbox).")
            self._save_step_screenshot(evidence_dir, 2, "search_failed", log)
            step_record("search", False, t0)

            # Save evidence + return early
            final_url = self.page.url
            self._save_text(os.path.join(evidence_dir, "last_url.txt"), final_url)
            self._save_text(os.path.join(evidence_dir, "agent_log.txt"), "\n".join(log))

            summary = {
                "final_outcome": "FAIL_SEARCH",
                "final_url": final_url,
                "total_duration_sec": round(time.time() - start_time, 3),
                "captcha_happened": captcha_happened,
                "manual_intervention": manual_intervention,
                "click_failures": sum(1 for ln in log if "Click failed" in ln),
                "steps": steps,
            }
            self._save_json(os.path.join(evidence_dir, "trace_summary.json"), summary)
            return log, summary

        # CAPTCHA after search
        if self._looks_like_captcha():
            captcha_happened = True
            ok = self._handle_captcha_if_present(log, wait_seconds=captcha_wait_seconds)
            manual_intervention = manual_intervention or ok
            step_record("captcha_after_search", ok, time.time())

        # STEP 03: open product (pick one that is purchasable)
        t0 = time.time()
        opened = self._open_first_working_search_result(log, max_tries=max_result_tries)
        self._wait_stable()
        self._dismiss_popups(log)
        self._save_step_screenshot(evidence_dir, 3, "product_page", log)
        step_record("open_product", opened, t0)

        if not opened:
            final_url = self.page.url
            self._save_text(os.path.join(evidence_dir, "last_url.txt"), final_url)
            self._save_text(os.path.join(evidence_dir, "agent_log.txt"), "\n".join(log))

            summary = {
                "final_outcome": "FAIL_OPEN_PRODUCT",
                "final_url": final_url,
                "total_duration_sec": round(time.time() - start_time, 3),
                "captcha_happened": captcha_happened,
                "manual_intervention": manual_intervention,
                "click_failures": sum(1 for ln in log if "Click failed" in ln),
                "steps": steps,
            }
            self._save_json(os.path.join(evidence_dir, "trace_summary.json"), summary)
            return log, summary

        # CAPTCHA on product
        if self._looks_like_captcha():
            captcha_happened = True
            ok = self._handle_captcha_if_present(log, wait_seconds=captcha_wait_seconds)
            manual_intervention = manual_intervention or ok
            step_record("captcha_product_page", ok, time.time())

        # STEP 04: add to cart / buy now
        t0 = time.time()
        clicked = self._click_add_to_cart_robust(log)
        self._wait_stable()
        self._save_step_screenshot(evidence_dir, 4, "after_add_to_cart_attempt", log)
        step_record("add_to_cart_click", clicked, t0)

        # If smart wagon, leave to cart
        if self._is_smart_wagon():
            t0 = time.time()
            log.append("Detected Smart Wagon cart flow. Trying to go to standard cart view...")
            ok = self._leave_smart_wagon_to_cart(log)
            self._wait_stable()
            self._save_step_screenshot(evidence_dir, 5, "cart_page", log)
            step_record("leave_smart_wagon", ok, t0)
        else:
            self._save_step_screenshot(evidence_dir, 5, "cart_or_final_state", log)

        final_url = self.page.url
        ok_cart = self._is_cart_page() or self._is_smart_wagon()

        # Save evidence files
        self._save_text(os.path.join(evidence_dir, "last_url.txt"), final_url)
        self._save_text(os.path.join(evidence_dir, "agent_log.txt"), "\n".join(log))

        summary = {
            "final_outcome": "SUCCESS" if ok_cart else ("PARTIAL_OR_UNKNOWN" if clicked else "FAIL_ADD_TO_CART"),
            "final_url": final_url,
            "total_duration_sec": round(time.time() - start_time, 3),
            "captcha_happened": captcha_happened,
            "manual_intervention": manual_intervention,
            "click_failures": sum(1 for ln in log if "Click failed" in ln),
            "steps": steps,
        }
        self._save_json(os.path.join(evidence_dir, "trace_summary.json"), summary)

        return log, summary

    def close(self):
        try:
            self.context.close()
        except Exception:
            pass
        self.playwright.stop()

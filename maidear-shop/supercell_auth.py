import asyncio
import logging
import random
from playwright.async_api import async_playwright

logger = logging.getLogger(__name__)

# SOCKS5 proxy on Amsterdam VPS, routes through SiriusVPN WireGuard
HTTP_PROXY = {"server": "http://193.43.249.245:8000"}

async def send_supercell_code(email: str) -> dict:
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=False,
                HTTP_PROXY={
                    "server": "http://193.43.249.245:8000",
                    "username": "3XtczF",
                    "password": "dyYfR5"
                },
                args=["--no-sandbox", "--disable-setuid-sandbox"]
            )
            context = await browser.new_context(
                user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
                locale="en-US",
                timezone_id="Europe/Amsterdam",
                viewport={"width": 1280, "height": 800},
            )
            page = await context.new_page()

            result = {"ok": False, "error": "timeout"}

            async def on_response(resp):
                if "pinAuthentication.start" in resp.url:
                    try:
                        body = await resp.json()
                    except Exception:
                        body = {}
                    logger.info(f"pinAuthentication.start status={resp.status} body={body}")
                    ok = body.get("ok", False)
                    if ok:
                        result["ok"] = True
                        result["state"] = body.get("data", {}).get("state", "")
                        result.pop("error", None)
                    else:
                        result["ok"] = False
                        result["error"] = body.get("error") or body.get("message") or str(body)
                    result["body"] = body

            page.on("response", on_response)

            await page.goto("https://store.supercell.com/", timeout=30000)
            await page.wait_for_timeout(random.randint(2000, 3000))

            try:
                await page.click("text=Accept All Cookies", timeout=3000)
                await page.wait_for_timeout(random.randint(500, 900))
            except Exception:
                pass

            await page.click("text=LOG IN", timeout=10000)
            await page.wait_for_timeout(4000)
            await page.wait_for_selector("input[type='email']", timeout=10000)
            await page.click("input[type='email']")
            await page.wait_for_timeout(random.randint(300, 600))

            for ch in email:
                await page.keyboard.type(ch, delay=random.randint(50, 120))

            await page.wait_for_timeout(random.randint(500, 900))
            submit = await page.query_selector("button[type='submit']")
            if submit:
                await submit.click()
            await page.wait_for_timeout(6000)
            await browser.close()

            logger.info(f"send_supercell_code({email}): {result}")
            return result

    except Exception as e:
        logger.error(f"send_supercell_code error: {e}")
        return {"ok": False, "error": str(e)}


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO)
    email = sys.argv[1] if len(sys.argv) > 1 else "test@example.com"
    result = asyncio.run(send_supercell_code(email))
    print(result)

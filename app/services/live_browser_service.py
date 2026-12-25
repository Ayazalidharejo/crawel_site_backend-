import asyncio
import logging
from typing import Any

from fastapi import WebSocket

logger = logging.getLogger(__name__)

# Injected directly into the REAL webpage's DOM inside Chromium!
# Uses real getBoundingClientRect() of actual headings, links, buttons & text,
# walks an 8-legged IK spider over them, highlights the REAL DOM elements, and scrolls top-to-bottom.
INJECTED_SPIDER_JS = r"""
(() => {
  if (window.__getIdeaSpiderActive) return;
  window.__getIdeaSpiderActive = true;

  const canvas = document.createElement('canvas');
  canvas.id = '__getidea_spider_canvas';
  Object.assign(canvas.style, {
    position: 'fixed',
    top: '0',
    left: '0',
    width: '100vw',
    height: '100vh',
    pointerEvents: 'none',
    zIndex: '2147483647',
  });
  (document.body || document.documentElement).appendChild(canvas);

  const ctx = canvas.getContext('2d');
  const resize = () => {
    canvas.width = window.innerWidth;
    canvas.height = window.innerHeight;
  };
  resize();
  window.addEventListener('resize', resize);

  const COLORS = ['#22d3ee', '#f43f5e', '#a3e635', '#c084fc', '#fbbf24'];

  function solve2BoneIK(x0, y0, tx, ty, l1, l2, bendDir) {
    const dx = tx - x0;
    const dy = ty - y0;
    const dist = Math.max(1, Math.min(l1 + l2 - 0.5, Math.hypot(dx, dy)));
    const a = (l1 * l1 - l2 * l2 + dist * dist) / (2 * dist);
    const h = Math.sqrt(Math.max(0, l1 * l1 - a * a));
    const mx = x0 + (a * dx) / dist;
    const my = y0 + (a * dy) / dist;
    return {
      kx: mx + (bendDir * h * -dy) / dist,
      ky: my + (bendDir * h * dx) / dist,
    };
  }

  const visitedEls = new WeakSet();

  function getVisibleRealElements() {
    const nodes = Array.from(document.querySelectorAll('h1, h2, h3, p, li, a, button'));
    const unvisited = [];
    for (const el of nodes) {
      if (el.id === '__getidea_spider_canvas' || visitedEls.has(el)) continue;
      const rect = el.getBoundingClientRect();
      const text = (el.innerText || '').trim();
      if (
        text.length >= 3 &&
        rect.width >= 24 &&
        rect.height >= 12 &&
        rect.width < window.innerWidth * 0.92 &&
        rect.top >= 70 &&
        rect.bottom <= window.innerHeight - 15
      ) {
        unvisited.push({ el, rect, text: text.slice(0, 48) });
      }
      if (unvisited.length >= 25) break;
    }
    return unvisited;
  }

  let bodyX = window.innerWidth * 0.35;
  let bodyY = 120;
  let bodyAngle = 0.2;
  let targetIdx = 0;
  let colorIdx = 0;
  let frame = 0;
  let highlightedEl = null;

  const legAngles = [-1.05, -0.55, 0.45, 1.05];
  const legs = [];
  for (const side of [-1, 1]) {
    legAngles.forEach((ang, idx) => {
      const idealAngle = side * (Math.PI / 2) + ang * 0.55;
      const idealDist = 72 + (idx === 1 || idx === 2 ? 14 : 0);
      const fx = bodyX + Math.cos(idealAngle) * idealDist;
      const fy = bodyY + Math.sin(idealAngle) * idealDist;
      legs.push({
        side, idx,
        footX: fx, footY: fy,
        startX: fx, startY: fy,
        targetX: fx, targetY: fy,
        stepT: 1, idealAngle, idealDist,
      });
    });
  }

  function highlightRealElement(el, color) {
    if (highlightedEl && highlightedEl !== el) {
      highlightedEl.style.outline = '';
      highlightedEl.style.boxShadow = '';
    }
    el.style.outline = `2px solid ${color}`;
    el.style.boxShadow = `0 0 14px ${color}88`;
    el.style.borderRadius = '4px';
    highlightedEl = el;
    window.__getIdeaLastTouched = `${el.tagName.toLowerCase()}: ${(el.innerText || '').trim().slice(0, 64)}`;
  }

  function tick() {
    frame += 1;
    ctx.clearRect(0, 0, canvas.width, canvas.height);

    // Fast smooth top-to-bottom scroll of the real webpage; signal page_complete ONLY when bottom is reached!
    const maxScroll = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
    if (window.scrollY < maxScroll - 4) {
      window.scrollBy(0, 9);
      window.__getIdeaBottomTicks = 0;
    } else {
      window.__getIdeaBottomTicks = (window.__getIdeaBottomTicks || 0) + 1;
      if (window.__getIdeaBottomTicks >= 35) {
        window.__getIdeaPageComplete = true;
      }
    }

    const targets = getVisibleRealElements();
    const goal = targets[targetIdx % Math.max(1, targets.length)];
    if (goal) {
      const gx = Math.max(80, Math.min(canvas.width - 80, goal.rect.left + goal.rect.width / 2));
      const gy = Math.max(60, Math.min(canvas.height - 60, goal.rect.top + goal.rect.height / 2));
      const dx = gx - bodyX;
      const dy = gy - bodyY;
      const dist = Math.hypot(dx, dy);

      if (dist < 26) {
        const col = COLORS[colorIdx++ % COLORS.length];
        visitedEls.add(goal.el);
        highlightRealElement(goal.el, col);
        targetIdx = 0;
      } else {
        bodyX += (dx / dist) * 6.5;
        bodyY += (dy / dist) * 6.5;
        const targetAng = Math.atan2(dy, dx);
        let diff = targetAng - bodyAngle;
        while (diff > Math.PI) diff -= Math.PI * 2;
        while (diff < -Math.PI) diff += Math.PI * 2;
        bodyAngle += diff * 0.08;
      }
    }

    // Update 8 IK legs to step onto real DOM elements
    const activeStepping = legs.filter((l) => l.stepT < 1).length;
    for (const leg of legs) {
      const worldAng = bodyAngle + leg.idealAngle;
      const idealX = bodyX + Math.cos(worldAng) * leg.idealDist;
      const idealY = bodyY + Math.sin(worldAng) * leg.idealDist;
      if (leg.stepT >= 1) {
        const stretch = Math.hypot(idealX - leg.footX, idealY - leg.footY);
        if (stretch > 38 && activeStepping < 2) {
          let bestX = idealX;
          let bestY = idealY;
          let bestD = 9999;
          for (const t of targets) {
            const cx = t.rect.left + t.rect.width / 2;
            const cy = t.rect.top + t.rect.height / 2;
            const d = Math.hypot(cx - idealX, cy - idealY);
            if (d < bestD && d < 120) {
              bestD = d;
              bestX = cx;
              bestY = cy;
            }
          }
          leg.startX = leg.footX;
          leg.startY = leg.footY;
          leg.targetX = bestX;
          leg.targetY = bestY;
          leg.stepT = 0;
        }
      } else {
        leg.stepT = Math.min(1, leg.stepT + 0.28);
        const ease = leg.stepT * (2 - leg.stepT);
        leg.footX = leg.startX + (leg.targetX - leg.startX) * ease;
        leg.footY = leg.startY + (leg.targetY - leg.startY) * ease;
      }
    }

    // Draw 8 IK legs
    for (const leg of legs) {
      const ax = bodyX + Math.cos(bodyAngle + leg.side * 0.4) * (10 - leg.idx * 5);
      const ay = bodyY + Math.sin(bodyAngle + leg.side * 0.4) * (10 - leg.idx * 5);
      const { kx, ky } = solve2BoneIK(ax, ay, leg.footX, leg.footY, 50, 54, leg.side);

      ctx.strokeStyle = '#22d3ee';
      ctx.lineWidth = 2.2;
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      ctx.beginPath();
      ctx.moveTo(ax, ay);
      ctx.lineTo(kx, ky);
      ctx.lineTo(leg.footX, leg.footY);
      ctx.stroke();

      ctx.fillStyle = '#f43f5e';
      ctx.beginPath();
      ctx.arc(kx, ky, 3, 0, Math.PI * 2);
      ctx.arc(leg.footX, leg.footY, 3.2, 0, Math.PI * 2);
      ctx.fill();
    }

    // Draw sleek rectangular spider chassis
    ctx.save();
    ctx.translate(bodyX, bodyY);
    ctx.rotate(bodyAngle);
    ctx.fillStyle = '#060b14';
    ctx.strokeStyle = '#22d3ee';
    ctx.lineWidth = 2.2;
    ctx.beginPath();
    ctx.roundRect(-18, -8, 36, 16, 4);
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = '#22d3ee';
    ctx.beginPath();
    ctx.arc(9, 0, 3, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  setInterval(tick, 40);
})();
"""


import base64
import threading
import time


def _run_sync_browser(
    target_url: str,
    frame_queue: asyncio.Queue,
    loop: asyncio.AbstractEventLoop,
    stop_event: threading.Event,
) -> None:
    """Run Playwright sync API in a dedicated thread (works 100% on Windows with uvicorn --reload)."""
    from playwright.sync_api import sync_playwright

    def send(payload: dict[str, Any]) -> None:
        if not stop_event.is_set():
            loop.call_soon_threadsafe(frame_queue.put_nowait, payload)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=[
                    "--no-sandbox",
                    "--disable-setuid-sandbox",
                    "--disable-dev-shm-usage",
                ],
            )
            context = browser.new_context(
                viewport={"width": 1024, "height": 580},
                bypass_csp=True,
            )
            page = context.new_page()

            send({"type": "status", "message": f"Loading {target_url} in Chromium…"})
            context.add_init_script(INJECTED_SPIDER_JS)

            cdp = context.new_cdp_session(page)

            last_sent = 0.0

            def on_screencast_frame(params: dict[str, Any]) -> None:
                nonlocal last_sent
                try:
                    now = time.monotonic()
                    if not stop_event.is_set() and (now - last_sent) >= 0.14:
                        last_sent = now
                        send(
                            {
                                "type": "frame",
                                "data": params["data"],
                                "url": page.url,
                            }
                        )
                    cdp.send(
                        "Page.screencastFrameAck",
                        {"sessionId": params["sessionId"]},
                    )
                except Exception:
                    pass

            cdp.on("Page.screencastFrame", on_screencast_frame)
            cdp.send(
                "Page.startScreencast",
                {
                    "format": "jpeg",
                    "quality": 38,
                    "maxWidth": 720,
                    "maxHeight": 410,
                    "everyNthFrame": 3,
                },
            )

            page.goto(target_url, wait_until="domcontentloaded", timeout=18000)
            try:
                page.evaluate(INJECTED_SPIDER_JS)
            except Exception:
                pass
            send({"type": "status", "message": "LIVE 15 FPS CHROMIUM · SPIDER ACTIVE"})

            while not stop_event.is_set():
                page.wait_for_timeout(400)
                try:
                    if not page.evaluate("Boolean(document.getElementById('__getidea_spider_canvas'))"):
                        page.evaluate("window.__getIdeaSpiderActive = false;")
                        page.evaluate(INJECTED_SPIDER_JS)
                    if page.evaluate("Boolean(window.__getIdeaPageComplete)"):
                        send({"type": "page_complete", "url": page.url})
                        break
                except Exception:
                    pass

            browser.close()
    except Exception as exc:
        logger.warning("Live Chromium thread error for %s: %s", target_url, exc)
        send({"type": "error", "message": f"Browser error: {exc}"})
    finally:
        loop.call_soon_threadsafe(frame_queue.put_nowait, None)


async def stream_live_crawler(websocket: WebSocket, target_url: str) -> None:
    """Open target_url in real Playwright Chromium, inject the DOM spider, and stream live video frames."""
    await websocket.accept()
    loop = asyncio.get_running_loop()
    frame_queue: asyncio.Queue = asyncio.Queue(maxsize=4)
    stop_event = threading.Event()

    worker = threading.Thread(
        target=_run_sync_browser,
        args=(target_url, frame_queue, loop, stop_event),
        daemon=True,
    )
    worker.start()

    try:
        while True:
            item = await frame_queue.get()
            if item is None:
                break
            # Drain older frames if queue backed up so stream stays real-time
            while not frame_queue.empty():
                nxt = frame_queue.get_nowait()
                if nxt is None:
                    item = None
                    break
                item = nxt
            if item is None:
                break
            await websocket.send_json(item)
    except Exception as exc:
        logger.info("Live crawler WebSocket closed for %s: %s", target_url, exc)
    finally:
        stop_event.set()

from fastapi import APIRouter, WebSocket

from app.services.live_browser_service import stream_live_crawler

router = APIRouter(tags=["live-crawler"])


@router.websocket("/ws/live-crawler")
async def live_crawler_websocket(websocket: WebSocket, url: str = "https://example.com"):
    if not url.startswith(("http://", "https://")):
        url = f"https://{url}"
    await stream_live_crawler(websocket, url)

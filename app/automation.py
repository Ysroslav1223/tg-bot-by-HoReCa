"""Only enabled on the internal Compose network with SCHEDULE_DRIVER=n8n."""
import asyncio
import logging

from aiohttp import web

from .scheduler import cycle


def application(bot, scheduled):
    app = web.Application(client_max_size=1024)
    lock = asyncio.Lock()

    async def trigger(request):
        if lock.locked():
            return web.json_response({"status": "busy"})
        async with lock:
            try:
                status = await cycle(bot, scheduled)
            except Exception as exc:
                logging.error("Workflow failed: %s", type(exc).__name__)
                raise web.HTTPServiceUnavailable() from None
        return web.json_response({"status": status}, status=503 if status == "failed" else 200)

    app.router.add_post("/daily", trigger)
    return app


async def serve(bot, scheduled):
    runner = web.AppRunner(application(bot, scheduled), access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, "0.0.0.0", 8090).start()
        logging.info("Waiting for n8n schedule")
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()

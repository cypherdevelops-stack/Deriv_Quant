import asyncio


class EventHub:
    """Small bounded in-process event broadcaster for dashboard WebSocket clients."""
    def __init__(self):
        self._queues = set()
        self._lock = asyncio.Lock()

    async def subscribe(self):
        queue = asyncio.Queue(maxsize=200)
        async with self._lock:
            self._queues.add(queue)
        return queue

    async def unsubscribe(self, queue):
        async with self._lock:
            self._queues.discard(queue)

    async def publish(self, event):
        async with self._lock:
            queues = list(self._queues)
        for queue in queues:
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                pass

"""Process-isolated connection lifecycle tests for the optional Solo transport."""

import _winapi as win
import os
import tempfile
import time
import unittest
from contextlib import closing
from unittest.mock import patch

from lab.build_solo import DATA
from lab.solo_wake_bench import TestClient


@unittest.skipUnless(__name__ == "__main__", "run in its own process")
class WakeTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "LOCALAPPDATA": root,
                    "ProgramW6432": str(DATA / "empty-program-files"),
                },
            )
        )
        from lab.solo_host import BASE, SoloHost
        from lab.solo_trial import configure
        from lab.solo_wake import Wake, finish

        self.assertIsNone(BASE)
        self.finish = finish
        self.host = host = SoloHost(":memory:")
        host.transport = Wake()
        configure(host, (), False, False, False, False)
        host.start()
        self.addCleanup(self.shutdown)
        self.assertTrue(host.ready.wait(10))
        self.assertFalse(host.error)

    def shutdown(self):
        if self.host:
            host, self.host = self.host, None
            host.shutdown()
            self.assertFalse(host.worker.is_alive())
            self.assertFalse(host.transport.listener.is_alive())
            self.assertFalse(host.transport.clients)
            self.assertFalse(host.error)

    def wait_clients(self, count):
        deadline = time.monotonic() + 3
        while len(self.host.transport.clients) != count and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertEqual(len(self.host.transport.clients), count)

    def send(self, client, i, py):
        data = f"010{i}\n{self.host.policy.version}|cost.exe\n{py}\n".encode(
            "utf-16-le"
        )
        op, _ = win.WriteFile(client.h, data, True)
        self.assertEqual(self.finish(op, client.stop, 2000), (len(data), 0))

    def test_stop_with_idle_readers(self):
        for _ in range(8):
            self.enterContext(closing(TestClient(self.host)))
        self.wait_clients(8)
        readers = list(self.host.transport.clients.values())
        self.shutdown()
        self.assertFalse(any(t.is_alive() for t in readers))

    def test_abrupt_disconnect(self):
        for i in range(40):
            with closing(TestClient(self.host)) as client:
                self.send(client, i, "w")
        self.wait_clients(0)
        with closing(TestClient(self.host)) as fresh:
            self.assertEqual(fresh.exchange(99, "wojt")[2].split("\t")[0], "我今天")

    def test_burst_latest(self):
        with closing(TestClient(self.host)) as client:
            for i in range(80):
                self.send(client, i, ("w", "wo", "woj", "wojt")[i % 4])
            for _ in range(250):
                op, _ = win.ReadFile(client.h, 8192, True)
                n, err = self.finish(op, client.stop, 3000)
                self.assertTrue(n and not err)
                seq, stage, _, words, _ = op.getbuffer().decode("utf-16-le").split("\n")
                if seq == "01079" and stage.startswith("F"):
                    self.assertEqual(words.split("\t")[0], "我今天")
                    return
            self.fail("missing final request")

    def test_silent_receiver(self):
        with closing(TestClient(self.host)) as stalled:
            self.wait_clients(1)
            pipe = next(iter(self.host.transport.clients))
            # Exercise only the experimental writer with a full local buffer.
            for _ in range(32):
                if not pipe.send(bytes(4096)):
                    break
            else:
                self.fail("no backpressure")
            with closing(TestClient(self.host)) as other:
                self.assertEqual(other.exchange(1, "wojt")[2].split("\t")[0], "我今天")
            self.assertTrue(stalled.h)


if __name__ == "__main__":
    unittest.main()

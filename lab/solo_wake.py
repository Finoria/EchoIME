"""Opt-in experiment for the isolated Solo host. No change to the client protocol."""

import _winapi as win
import ctypes as c
from ctypes import wintypes as w
from threading import Thread

from broker import P, Pipe, api, close, create, k

new_event = api(k, "CreateEventW", w.HANDLE, P, w.BOOL, w.BOOL, w.LPCWSTR)
signal = api(k, "SetEvent", w.BOOL, w.HANDLE)


def finish(operation, stop, timeout=win.INFINITE):
    """Drain cancelled I/O before releasing its event or buffer."""
    try:
        if win.WaitForMultipleObjects([stop, operation.event], False, timeout) == 1:
            return operation.GetOverlappedResult(True)
    except BaseException:
        operation.cancel()
        operation.GetOverlappedResult(True)
        raise
    operation.cancel()
    operation.GetOverlappedResult(True)
    return 0, win.ERROR_OPERATION_ABORTED


class Client(Pipe):
    def __init__(self, owner, handle):
        self.owner = owner
        self.handle = handle

    def receive(self):
        try:
            op, status = win.ReadFile(self.handle, 2048, True)
            if status not in (0, win.ERROR_IO_PENDING):
                return None
            n, err = finish(op, self.owner.stop)
            if n and not err:
                return op.getbuffer()
        except OSError:
            pass
        return None

    def send(self, data):
        try:
            op, _ = win.WriteFile(self.handle, data, True)
            # As with the existing nonblocking writer, never stall on a full client.
            n, err = finish(op, self.owner.stop, 0)
            return not err and n == len(data)
        except OSError:
            return False

    def close(self):
        self.owner.clients.pop(self, None)
        close(self.handle)


class Wake:
    def __init__(self):
        self.stop = new_event(None, True, False, None)
        if not self.stop:
            raise c.WinError(c.get_last_error())
        self.clients = {}
        self.listener = None

    def listen(self, host, sa):
        while not host.stop.is_set():
            h = create(
                host.name,
                3 | win.FILE_FLAG_OVERLAPPED,
                0xE,
                64,
                65536,
                8192,
                0,
                c.byref(sa),
            )
            if h == P(-1).value:
                raise c.WinError(c.get_last_error())
            try:
                host.publish_endpoint()
                try:
                    op = win.ConnectNamedPipe(h, True)
                    _, err = finish(op, self.stop)
                except OSError as exc:
                    err = exc.winerror
                if err in (
                    win.ERROR_BROKEN_PIPE,
                    win.ERROR_NO_DATA,
                    win.ERROR_OPERATION_ABORTED,
                ):
                    continue
                if err not in (0, win.ERROR_PIPE_CONNECTED):
                    raise c.WinError(err)
                client = Client(self, h)
                thread = Thread(target=host.reader, args=(client,), daemon=True)
                self.clients[client] = thread
                h = None
                thread.start()
            finally:
                if h is not None:
                    close(h)

    def shutdown(self):
        signal(self.stop)
        if self.listener:
            self.listener.join()
        for client, thread in list(self.clients.items()):
            thread.join()
            client.close()
        close(self.stop)

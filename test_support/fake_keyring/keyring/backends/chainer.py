"""Test double for ``keyring.backends.chainer``."""


class ChainerBackend:
    """Forwards to children, like the real container backend."""

    def __init__(self, backends=None):
        self.backends = list(backends or [])

    @property
    def name(self):
        return "Chainer (TEST DOUBLE)"

    @property
    def priority(self):
        return 10

    def set_password(self, service, username, password):
        for b in self.backends:
            b.set_password(service, username, password)

    def get_password(self, service, username):
        for b in self.backends:
            v = b.get_password(service, username)
            if v:
                return v
        return None

    def delete_password(self, service, username):
        for b in self.backends:
            b.delete_password(service, username)

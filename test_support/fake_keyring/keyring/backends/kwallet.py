"""Test double for ``keyring.backends.kwallet``."""


class DBusKeyring:
    @property
    def name(self):
        return "KWallet (TEST DOUBLE)"

    @property
    def priority(self):
        return 5

    def set_password(self, service, username, password):
        raise RuntimeError("no kwallet on this host")

    def get_password(self, service, username):
        raise RuntimeError("no kwallet on this host")

    def delete_password(self, service, username):
        raise RuntimeError("no kwallet on this host")

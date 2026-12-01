"""Test double for ``keyring.backends.macOS``."""


class Keyring:
    @property
    def name(self):
        return "macOS Keychain (TEST DOUBLE)"

    @property
    def priority(self):
        return 5

    def set_password(self, service, username, password):
        raise RuntimeError("no macOS keychain on this host")

    def get_password(self, service, username):
        raise RuntimeError("no macOS keychain on this host")

    def delete_password(self, service, username):
        raise RuntimeError("no macOS keychain on this host")

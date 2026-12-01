"""Test double for ``keyring.backends.null`` (stores nothing)."""


class Keyring:
    @property
    def name(self):
        return "null Keyring (TEST DOUBLE)"

    @property
    def priority(self):
        return 0

    def set_password(self, service, username, password):
        return None

    def get_password(self, service, username):
        return None

    def delete_password(self, service, username):
        return None

"""Test double for ``keyring.backends.fail`` (an unusable backend)."""


class Keyring:
    @property
    def name(self):
        return "fail Keyring (TEST DOUBLE)"

    @property
    def priority(self):
        return 0

    def set_password(self, service, username, password):
        raise RuntimeError("fail backend")

    def get_password(self, service, username):
        raise RuntimeError("fail backend")

    def delete_password(self, service, username):
        raise RuntimeError("fail backend")

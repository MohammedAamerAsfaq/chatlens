class ConnectorError(Exception):
    """A connection step failed. `detail` is safe to show to the user; `field` names the input at fault."""

    def __init__(self, detail, *, field=None, code='connection_failed'):
        self.detail = detail
        self.field = field
        self.code = code
        super().__init__(detail)


class NotConfiguredError(ConnectorError):
    """The server lacks the app credentials this connection method needs."""

    def __init__(self, detail):
        super().__init__(detail, code='not_configured')

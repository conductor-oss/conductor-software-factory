import os
import sys

from factory_auth import Login, Store

login = Login(
    Store(os.environ["AUTH_DB"]),
    *(
        os.environ[name]
        for name in (
            "OIDC_ISSUER",
            "OIDC_CLIENT_ID",
            "OIDC_CLIENT_SECRET",
            "OIDC_REDIRECT_URI",
        )
    ),
)
if sys.argv[1] == "begin":
    print(*login.begin(), sep="\n")
else:
    identity = login.finish(*sys.stdin.read().splitlines())
    print(identity["issuer"], identity["subject"], sep="\n")

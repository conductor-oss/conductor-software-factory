from django.test import Client


def signed_in(client: Client) -> Client:
    session = client.session
    session["factory_identity"] = {"issuer": "https://issuer.example", "subject": "test-subject"}
    session.save()
    return client

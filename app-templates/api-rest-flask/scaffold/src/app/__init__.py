"""The app: a REST API over PostgreSQL, with Conductor for work longer than a request.

The Flask app factory is app.factory.create_app; importing this package does nothing (the worker never loads Flask).
"""

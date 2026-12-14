from nats.errors import Error as NatsError

DEPENDENCY_ERRORS = (NatsError, OSError, RuntimeError, ValueError)

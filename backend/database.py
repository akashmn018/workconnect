import os
from typing import Dict, Optional, Union

import mysql.connector
from flask import Flask, current_app, g
from mysql.connector.connection import MySQLConnection


class DatabaseConfigurationError(RuntimeError):
    """Raised when required MySQL environment settings are missing or invalid."""


class DatabaseConnectionError(RuntimeError):
    """Raised when WorkConnect cannot safely establish its MySQL connection."""


def _connection_settings() -> Dict[str, Union[str, int]]:
    user = os.environ.get("MYSQL_USER", "").strip()
    password = os.environ.get("MYSQL_PASSWORD", "")
    if not user or not password:
        raise DatabaseConfigurationError(
            "Set the MYSQL_USER and MYSQL_PASSWORD environment variables."
        )

    host = os.environ.get("MYSQL_HOST", "127.0.0.1").strip()
    database = os.environ.get("MYSQL_DATABASE", "workconnect").strip()
    if not host or not database:
        raise DatabaseConfigurationError(
            "MYSQL_HOST and MYSQL_DATABASE must not be empty."
        )

    try:
        port = int(os.environ.get("MYSQL_PORT", "3306"))
    except ValueError:
        raise DatabaseConfigurationError(
            "MYSQL_PORT must be an integer between 1 and 65535."
        ) from None

    if not 1 <= port <= 65535:
        raise DatabaseConfigurationError(
            "MYSQL_PORT must be an integer between 1 and 65535."
        )

    return {
        "host": host,
        "port": port,
        "user": user,
        "password": password,
        "database": database,
        "connection_timeout": 5,
        "charset": "utf8mb4",
    }


def get_db_connection() -> MySQLConnection:
    """Return one lazy MySQL connection for the current Flask app context."""
    connection = g.get("workconnect_mysql_connection")
    if connection is not None:
        return connection

    try:
        connection = mysql.connector.connect(**_connection_settings())
    except mysql.connector.Error:
        current_app.logger.error(
            "MySQL connection failed; check the database service and environment configuration."
        )
        raise DatabaseConnectionError(
            "Unable to connect to the WorkConnect database."
        ) from None

    g.workconnect_mysql_connection = connection
    return connection


def close_db_connection(_error: Optional[BaseException] = None) -> None:
    """Close the context's connection at the end of a Flask request."""
    connection = g.pop("workconnect_mysql_connection", None)
    if connection is None:
        return

    try:
        connection.close()
    except mysql.connector.Error:
        current_app.logger.error("Could not close the WorkConnect MySQL connection.")
        raise DatabaseConnectionError(
            "Unable to close the WorkConnect database connection."
        ) from None


def init_app(app: Flask) -> None:
    """Register database cleanup with a Flask application."""
    app.teardown_appcontext(close_db_connection)

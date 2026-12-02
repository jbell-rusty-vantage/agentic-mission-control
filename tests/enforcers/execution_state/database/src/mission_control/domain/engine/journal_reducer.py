import sqlite3


def save(state):
    with sqlite3.connect("shadow.db") as connection:
        connection.execute("REPLACE INTO journal VALUES (?)", (state,))

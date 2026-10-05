#!/bin/bash
set -e

# Function to check if PostgreSQL is ready using shared connector
wait_for_postgres() {
  echo "Waiting for PostgreSQL to be ready..."
  echo "DB_LOCAL: ${DB_LOCAL}"
  echo "DB_CONNECTION_NAME: ${DB_CONNECTION_NAME}"
  echo "DB_USER: ${DB_USER}"
  echo "DB_NAME: ${DB_NAME}"
  
  # Try to connect using the shared connector (same as the application uses)
  until python -c "
import sys, time
from shared.database.connector import PostgreSQLConnector
from sqlalchemy import text

retry_count = 0
max_retries = 30 # Wait up to 60 seconds
connector = PostgreSQLConnector()

while retry_count < max_retries:
    try:
        print(f'Attempt {retry_count + 1}/{max_retries}: Connecting to PostgreSQL using shared connector...')
        engine = connector.connect()
        with engine.connect() as conn:
            conn.execute(text('SELECT 1'))
        print('Connection successful!')
        connector.close()
        sys.exit(0)
    except Exception as e:
        print(f'Connection failed: {e}', file=sys.stderr)
        retry_count += 1
        time.sleep(2)

print(f'Failed to connect after {max_retries} attempts.', file=sys.stderr)
connector.close()
sys.exit(1)
"; do
    # The loop continues as long as the python script exits with non-zero status
    echo "PostgreSQL connect check failed, retrying..."
    # Sleep is handled inside the python script
  done
  echo "PostgreSQL is up and running!"
}

# Wait for PostgreSQL to be ready
wait_for_postgres

# Run the main application command (CMD)
exec "$@" 
import sqlalchemy


## Create
def create_dataset_table(db):
    with db.connect() as connection:
        connection.execute(
            sqlalchemy.text(
                """
                CREATE TABLE IF NOT EXISTS datasets (
                  id SERIAL PRIMARY KEY,
                  api_key TEXT NOT NULL,
                  email TEXT NOT NULL,
                  name TEXT NOT NULL, 
                  slug TEXT NOT NULL, 
                  description TEXT NOT NULL,
                  key_field TEXT NOT NULL, 
                  title_field TEXT NOT NULL, 
                  embedding_field TEXT NOT NULL, 
                  created_field TEXT NOT NULL, 
                  dot_field TEXT NOT NULL,
                  url_field TEXT,
                  image_field TEXT
                )
                """
            )
        )
        connection.commit()


## Add
def add_dataset(
    db,
    api_key,
    email,
    name,
    slug,
    description,
    key_field,
    title_field,
    embedding_field,
    created_field,
    dot_field,
    url_field=None,
    image_field=None,
):
    create_dataset_table(db)

    with db.connect() as connection:
        connection.execute(
            sqlalchemy.text(
                "INSERT INTO datasets (api_key, email, name, slug, description, key_field, title_field, embedding_field, created_field, dot_field, url_field, image_field) VALUES (:api_key, :email, :name, :slug, :description, :key_field, :title_field, :embedding_field, :created_field, :dot_field, :url_field, :image_field)",
            ),
            {
                "api_key": api_key,
                "email": email,
                "name": name,
                "slug": slug,
                "description": description,
                "key_field": key_field,
                "title_field": title_field,
                "embedding_field": embedding_field,
                "created_field": created_field,
                "dot_field": dot_field,
                "url_field": url_field,
                "image_field": image_field,
            },
        )
        connection.commit()


## Update
def update_dataset_title_field(db, id, title_field):
    with db.connect() as connection:
        connection.execute(
            sqlalchemy.text(
                "UPDATE datasets SET title_field = :title_field WHERE id = :id"
            ),
            {"id": id, "title_field": title_field},
        )
        connection.commit()


def update_dataset_dot_field(db, id, dot_field):
    with db.connect() as connection:
        connection.execute(
            sqlalchemy.text(
                "UPDATE datasets SET dot_field = :dot_field WHERE id = :id"
            ),
            {"id": id, "dot_field": dot_field},
        )
        connection.commit()


def update_dataset_url_field(db, id, url_field):
    with db.connect() as connection:
        connection.execute(
            sqlalchemy.text(
                "UPDATE datasets SET url_field = :url_field WHERE id = :id"
            ),
            {"id": id, "url_field": url_field},
        )
        connection.commit()


def update_dataset_image_field(db, id, image_field):
    with db.connect() as connection:
        connection.execute(
            sqlalchemy.text(
                "UPDATE datasets SET image_field = :image_field WHERE id = :id"
            ),
            {"id": id, "image_field": image_field},
        )
        connection.commit()


## Get
def get_all_dataset(db):
    with db.connect() as connection:
        result = connection.execute(
            sqlalchemy.text("SELECT * FROM datasets"),
        )
        return result.fetchall()


def get_all_dataset_slugs(db):
    with db.connect() as connection:
        result = connection.execute(
            sqlalchemy.text("SELECT slug FROM datasets"),
        )
        return [row[0] for row in result.fetchall()]


def get_one_dataset(db, id):
    with db.connect() as connection:
        result = connection.execute(
            sqlalchemy.text("SELECT * FROM datasets WHERE id = :id"), {"id": id}
        )
        return result.fetchone()


## Delete
def delete_all_dataset(db):
    with db.connect() as connection:
        connection.execute(
            sqlalchemy.text("DELETE * FROM datasets"),
        )
        connection.commit()


def delete_one_dataset(db, id):
    with db.connect() as connection:
        connection.execute(
            sqlalchemy.text("DELETE FROM datasets WHERE id = :id"), {"id": id}
        )
        connection.commit()


def delete_dataset_table(db):
    with db.connect() as connection:
        connection.execute(
            sqlalchemy.text("DROP TABLE IF EXISTS datasets"),
        )
        connection.commit()

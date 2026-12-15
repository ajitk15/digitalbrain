"""Make pgvector's index for search embeddings, or say why there is none."""

from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from platform_core import vector_index


class Command(BaseCommand):
    help = (
        "Create the pgvector column and HNSW indexes for search embeddings (as the "
        "database owner) and copy stored vectors in. Runs on every deploy too."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--check", action="store_true",
            help="Make nothing; fail when pgvector is installed but vectors are not indexed.",
        )

    def handle(self, *args, check=False, **options):
        if not check:
            for line in vector_index.ensure():
                self.stdout.write(line)
            return
        ready, version, sizes = vector_index.status()
        if not ready:
            self.stdout.write("Vector index: none; embeddings are searched in memory.")
            return
        left = vector_index._unfilled(connection, 1)
        self.stdout.write(
            f"Vector index: pgvector {version}, sizes {', '.join(map(str, sorted(sizes)))}."
        )
        if left:
            raise CommandError("Some stored vectors are not yet copied into the index.")

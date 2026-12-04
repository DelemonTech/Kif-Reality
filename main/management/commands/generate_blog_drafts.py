from django.core.management.base import BaseCommand, CommandError

from main.blog_generator import GeneratorError, generate_daily_drafts


class Command(BaseCommand):
    help = "Create today's blog drafts from the topic list (never publishes)."

    def add_arguments(self, parser):
        parser.add_argument('--pause', type=int, default=65,
                            help='Seconds to wait between articles (API rate limit).')

    def handle(self, *args, **options):
        try:
            created = generate_daily_drafts(pause=options['pause'], log=self.stdout.write)
        except GeneratorError as exc:
            raise CommandError(str(exc))
        self.stdout.write(self.style.SUCCESS(f'{len(created)} draft(s) created.'))

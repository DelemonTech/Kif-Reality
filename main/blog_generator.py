"""Writes KIF Realty blog drafts from the topic list using the Claude API.

Nothing here ever publishes: every generated post is saved as a draft.
"""
import json
import logging
import random
import re
import ssl
import textwrap
import threading
import time
from datetime import datetime, timedelta
from html import escape
from html.parser import HTMLParser
from io import BytesIO
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import anthropic
import requests
from django.conf import settings
from django.core.files.base import ContentFile
from django.db import connection
from django.db.models import F, Q
from django.urls import reverse
from django.utils import timezone
from django.utils.html import strip_tags
from django.utils.text import Truncator, slugify
from PIL import Image, ImageDraw, ImageFont
from requests.adapters import HTTPAdapter

from main.blog_duplicates import find_similar
from main.models import BlogAutomation, BlogPost, BlogTopic, Category

logger = logging.getLogger(__name__)

PIXABAY_URL = 'https://pixabay.com/api/'
OPENVERSE_URL = 'https://api.openverse.org/v1/images/'
FALLBACK_QUERIES = ('city skyline', 'modern apartment')
# Used to rank search results: we want property and city scenes, not decorative pictures.
_PEOPLE_TAGS = {'building', 'buildings', 'architecture', 'skyline', 'skyscraper', 'city', 'apartment',
                'house', 'villa', 'interior', 'home', 'tower', 'property', 'real estate', 'residential'}
_WORK_TAGS = {'modern', 'luxury', 'urban', 'living room', 'pool', 'balcony', 'handshake', 'keys', 'office'}
# Words too common to say anything about an article's subject.
_GENERIC_WORDS = {'city', 'building', 'modern', 'home', 'house', 'property', 'real', 'estate'}
_UNWANTED_TAGS = {'wallpaper', 'halloween', 'christmas', 'wedding', 'engagement', 'party', 'ruin',
                  'abandoned', 'kids', 'child', 'children', 'baby', 'selfie', 'bikini', 'beer', 'wine'}
MAX_PHOTO_BYTES = 8 * 1024 * 1024
LOCAL_TZ = ZoneInfo('Asia/Dubai')
MAX_ATTEMPTS = 3
LOGO_PATH = settings.BASE_DIR / 'static' / 'images' / 'logo-kif.png'
DEFAULT_CATEGORY = 'Dubai Real Estate'

# Site pages an article may link to (URL names without arguments).
SERVICE_PAGES = ['index', 'properties', 'developers', 'contact', 'about',
                 'off-plan-residential-properties', 'secondary-residential-properties',
                 'luxury-villas-townhouses', 'beachfront-Properties', 'commercial-properties',
                 'office-space-in-dubai', 'plots-for-sale']


class _SystemCertificates(HTTPAdapter):
    """Also trust the operating system's certificates. Antivirus HTTPS scanning (e.g. Avast)
    adds its own certificate there, which requests would otherwise reject."""

    def init_poolmanager(self, *args, **kwargs):
        kwargs['ssl_context'] = ssl.create_default_context()
        return super().init_poolmanager(*args, **kwargs)


http = requests.Session()
http.mount('https://', _SystemCertificates())
http.headers['User-Agent'] = 'kif-blog-draft-generator'


class GeneratorError(Exception):
    """This topic could not be turned into a draft."""


class SetupError(GeneratorError):
    """Nothing can be generated until the setup (key, model, limits) is fixed."""


# ───────── Cleaning the model's HTML ─────────

_ALLOWED_TAGS = {'p', 'h2', 'h3', 'h4', 'ul', 'ol', 'li', 'strong', 'em', 'blockquote',
                 'table', 'thead', 'tbody', 'tr', 'th', 'td', 'br', 'a'}


class _Cleaner(HTMLParser):
    """Keeps a small set of tags, drops every attribute except links to our own pages."""

    def __init__(self, allowed_links):
        super().__init__(convert_charrefs=True)
        self.allowed_links = allowed_links
        self.out = []
        self.open = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.skip += 1
            return
        tag = {'h1': 'h2', 'b': 'strong', 'i': 'em'}.get(tag, tag)
        if self.skip or tag not in _ALLOWED_TAGS:
            return
        if tag == 'br':
            self.out.append('<br>')
            return
        if tag == 'a':
            href = dict(attrs).get('href')
            if href not in self.allowed_links:
                return
            self.out.append(f'<a href="{escape(href)}">')
        else:
            self.out.append(f'<{tag}>')
        self.open.append(tag)

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.skip = max(0, self.skip - 1)
            return
        tag = {'h1': 'h2', 'b': 'strong', 'i': 'em'}.get(tag, tag)
        if self.skip or tag not in self.open:
            return
        while self.open:
            last = self.open.pop()
            self.out.append(f'</{last}>')
            if last == tag:
                break

    def handle_data(self, data):
        if not self.skip:
            self.out.append(escape(data, quote=False))

    def result(self):
        self.close()
        while self.open:
            self.out.append(f'</{self.open.pop()}>')
        return ''.join(self.out).strip()


def clean_html(raw):
    cleaner = _Cleaner({reverse(name) for name in SERVICE_PAGES})
    cleaner.feed(raw)
    html = cleaner.result()
    if not html.startswith('<'):
        html = f'<p>{html}</p>'
    return html


# ───────── Talking to Claude ─────────

def _build_messages(topic, config):
    links = '\n'.join(f'- {reverse(name)}' for name in SERVICE_PAGES)
    recent = BlogPost.objects.order_by('-created_at').values_list('title', flat=True)[:40]
    existing = '\n'.join(f'- {t}' for t in recent if t) or '- (none yet)'
    system = (
        'You write blog articles in English for KIF Realty, a RERA-registered real estate brokerage in '
        'Dubai, UAE, operating since 2011. Readers are property buyers, investors and tenants. '
        'Write helpful, specific, honest content with a professional tone, not sales hype. '
        'Never invent prices, rental yields, ROI figures, fees, laws, regulations, statistics, '
        'project names, handover dates or developer details. '
        'Where a specific figure, fee or rule is needed and it is not in the notes given to you, '
        'write [VERIFY] right after the statement so an editor can check it. '
        'Do not promise or guarantee returns. '
        'Reply with one JSON object only.'
    )
    user = f"""Write one article.

Topic: {topic.topic}
Notes and points to cover from the editor:
{topic.notes.strip() or '(none)'}

Length: about {config.word_count} words.

Return JSON with exactly these string fields:
"title": the article headline (under 80 characters)
"seo_title": title for search engines (50-60 characters)
"seo_description": meta description (140-160 characters)
"keywords": 5-8 search keywords, comma separated
"image_query": three stock photo searches of 1-2 simple English words each, separated by ";",
describing a scene that fits the article (for example "dubai skyline; luxury villa; apartment interior"
or "office building; handshake; city skyline").
"content_html": the article body as HTML using only p, h2, h3, ul, ol, li, strong, em, blockquote
and table, plus at most three <a href="..."> links chosen from this list of site pages:
{links}
End with a short paragraph inviting readers to contact KIF Realty, linking to the contact page.
Do not repeat the headline inside content_html.

Do not duplicate these existing articles:
{existing}"""
    return system, [{'role': 'user', 'content': user}]


_ARTICLE_FIELDS = ('title', 'seo_title', 'seo_description', 'keywords', 'image_query', 'content_html')
_ARTICLE_SCHEMA = {
    'type': 'object',
    'properties': {name: {'type': 'string'} for name in _ARTICLE_FIELDS},
    'required': list(_ARTICLE_FIELDS),
    'additionalProperties': False,
}


def _send_to_claude(**params):
    """One request to the Claude API. Kept separate so tests can replace it."""
    client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY, timeout=300, max_retries=0)
    return client.beta.messages.create(**params)


def _call_claude(system, messages, config, max_wait):
    if not settings.ANTHROPIC_API_KEY:
        raise SetupError('ANTHROPIC_API_KEY is empty. Paste your key into the .env file and restart the server.')
    params = {
        'model': config.model_name,
        'max_tokens': 16000,
        'system': system,
        'messages': messages,
        'output_config': {'effort': 'medium', 'format': {'type': 'json_schema', 'schema': _ARTICLE_SCHEMA}},
        # If Claude declines a request, the API retries it on a fallback model in the same call.
        'betas': ['server-side-fallback-2026-07-01'],
        'fallbacks': 'default',
    }

    for attempt in range(MAX_ATTEMPTS):
        try:
            response = _send_to_claude(**params)
        except anthropic.RateLimitError as exc:
            try:
                wait = float(exc.response.headers.get('retry-after', 60))
            except ValueError:
                wait = 60
            if wait > max_wait or attempt == MAX_ATTEMPTS - 1:
                raise SetupError(f'Claude rate limit reached. Try again in about {int(wait) + 1} seconds.') from exc
            time.sleep(wait + 1)
            continue
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError, anthropic.NotFoundError) as exc:
            raise SetupError(f'Claude error {exc.status_code}: {exc.message}') from exc
        except anthropic.APIStatusError as exc:
            error = SetupError if exc.status_code == 413 or exc.status_code >= 500 else GeneratorError
            raise error(f'Claude error {exc.status_code}: {exc.message}') from exc
        except anthropic.APIConnectionError as exc:
            raise SetupError(f'Could not reach Claude: {exc.__class__.__name__}') from exc

        if response.stop_reason == 'refusal':
            raise GeneratorError('Claude declined to write this topic. Reword the topic or its notes.')
        if response.stop_reason == 'max_tokens':
            raise GeneratorError('The article was cut off before it was finished.')
        text = next((block.text for block in response.content if block.type == 'text'), '')
        try:
            return json.loads(text)
        except ValueError as exc:
            raise GeneratorError('Claude returned a reply that was not valid JSON.') from exc


# ───────── Images ─────────

def make_cover(title):
    """A branded 1200x600 cover with the title on it, so each draft has its own image."""
    width, height = 1200, 600
    image = Image.new('RGB', (width, height), (14, 13, 11))
    draw = ImageDraw.Draw(image)
    draw.ellipse([840, -280, 1480, 360], outline=(244, 208, 63), width=26)
    draw.ellipse([920, -200, 1400, 280], outline=(70, 56, 24), width=12)
    draw.rectangle([0, height - 12, width, height], fill=(205, 160, 60))

    try:
        logo = Image.open(LOGO_PATH).convert('RGBA')
        logo.thumbnail((120, 120))
        image.paste(logo, (80, 60), logo)
    except OSError:
        pass  # a cover without the logo is still better than no draft

    for size, chars in ((64, 28), (54, 34), (44, 42)):
        lines = textwrap.wrap(title, chars)
        if len(lines) <= 4:
            break
    font = ImageFont.load_default(size=size)
    y = 230
    for line in lines[:5]:
        draw.text((80, y), line, font=font, fill=(255, 255, 255))
        y += int(size * 1.3)

    buffer = BytesIO()
    image.save(buffer, 'JPEG', quality=88)
    return buffer.getvalue()


# ───────── Matching stock photos ─────────
# Pixabay is used when PIXABAY_API_KEY is set; otherwise Openverse, which needs no key and is
# limited here to public-domain photos from StockSnap (Flickr results matched badly).

_CREDIT_RE = re.compile(r'\s*<p><em>Image by [^<]* on <a href="https://[^"]*"[^>]*>(?:Pixabay|Openverse)</a></em></p>')
_OPENVERSE_IMAGE_HOSTS = ('cdn.stocksnap.io',)


class PhotoError(Exception):
    """No photo could be fetched; the draft keeps a generated cover instead."""


def _used_photo_ids():
    names = BlogPost.objects.filter(featured_image__contains='photo-').values_list('featured_image', flat=True)
    return {match.group(1) for name in names if (match := re.search(r'photo-([0-9a-f]+)-', name))}


def _credit(author, page, site):
    return (f'<p><em>Image by {escape(str(author or "a contributor"), quote=False)} '
            f'on <a href="{escape(page)}">{site}</a></em></p>')


def _get_json(url, params):
    response = http.get(url, params=params, timeout=30)
    if response.status_code != 200:
        # Never include the request address here: it can contain the key.
        raise PhotoError(f'Photo search error {response.status_code}.')
    return response.json()


def _search_pixabay(words):
    data = _get_json(PIXABAY_URL, {
        'key': settings.PIXABAY_API_KEY, 'q': words[:100], 'image_type': 'photo',
        'orientation': 'horizontal', 'safesearch': 'true', 'per_page': 30,
    })
    for hit in data.get('hits', []):
        page = hit.get('pageURL', '')
        if not page.startswith('https://pixabay.com/'):
            page = 'https://pixabay.com/'
        yield (str(hit['id']), hit['largeImageURL'], ('pixabay.com', 'cdn.pixabay.com'),
               _credit(hit.get('user'), page, 'Pixabay'),
               {t.strip().lower() for t in str(hit.get('tags') or '').split(',')})


def _search_openverse(words):
    data = _get_json(OPENVERSE_URL, {
        'q': words[:100], 'license': 'cc0,pdm', 'source': 'stocksnap',
        'mature': 'false', 'page_size': 20,
    })
    for item in data.get('results', []):
        page = item.get('foreign_landing_url') or ''
        if not page.startswith('https://'):
            page = 'https://openverse.org/'
        yield (str(item['id']).replace('-', '')[:16], item['url'], _OPENVERSE_IMAGE_HOSTS,
               _credit(item.get('creator'), page, 'Openverse'),
               {str(t.get('name', '')).lower() for t in item.get('tags') or []})


def _score(tags, words, priority):
    """Higher is better: matches the subject, shows people, looks like a work setting."""
    score = 6 * min(2, len(tags & (words - _GENERIC_WORDS)))
    score += 5 if tags & _PEOPLE_TAGS else 0
    score += min(2, len(tags & _WORK_TAGS))
    score -= 12 * len(tags & _UNWANTED_TAGS)
    return score + 3 * priority


def _candidates(search, query, used):
    """Unused photos for the article's searches, best first."""
    subjects = [part.strip().lower() for part in query.split(';') if part.strip()][:3]
    words = {word for subject in subjects for word in subject.split()}
    found = {}

    def collect(text, priority):
        results = [r for r in search(text) if r[0] not in used]
        for position, result in enumerate(results):
            score = _score(result[4], words, priority) - position * 0.1
            if result[0] not in found or score > found[result[0]][0]:
                found[result[0]] = (score, result)
        return results

    for index, subject in enumerate(subjects):
        # Long searches often find nothing, so fall back to the first word.
        if not collect(subject, 3 - index) and ' ' in subject:
            collect(subject.split()[0], 3 - index)
    # General business scenes, only if the subject searches found too few pictures with people.
    for text in FALLBACK_QUERIES:
        if sum(1 for _, r in found.values() if r[4] & _PEOPLE_TAGS) >= 3:
            break
        collect(text, 0)
    # Pictures with people always come first; within each group the score decides.
    ordered = [result for _, result in sorted(
        found.values(), key=lambda item: (bool(item[1][4] & _PEOPLE_TAGS), item[0]), reverse=True)]
    # Pictures with identical tags are usually the same photo session: keep one near the top.
    distinct, repeats, seen = [], [], set()
    for result in ordered:
        key = frozenset(result[4]) or result[0]
        (repeats if key in seen else distinct).append(result)
        seen.add(key)
    return distinct + repeats


def find_photo(query):
    """Return (photo id, jpeg bytes, credit html) for an unused photo matching the query."""
    search = _search_pixabay if settings.PIXABAY_API_KEY else _search_openverse
    try:
        ranked = _candidates(search, query, _used_photo_ids())
        top = ranked[:6]
        random.shuffle(top)  # some variety among the best matches
        for photo_id, source, hosts, credit, _ in top + ranked[6:12]:
            if urlparse(source).scheme != 'https' or urlparse(source).hostname not in hosts:
                continue
            download = http.get(source, timeout=60)
            if download.status_code != 200 or len(download.content) > MAX_PHOTO_BYTES:
                continue
            picture = Image.open(BytesIO(download.content)).convert('RGB')
            if picture.width < picture.height:
                continue  # tall photos get badly cropped in the wide image frame
            picture.thumbnail((1600, 1600))
            buffer = BytesIO()
            picture.save(buffer, 'JPEG', quality=85)
            return photo_id, buffer.getvalue(), credit
    except PhotoError:
        raise
    except Exception as exc:  # network problems or an unexpected reply must not lose the article
        raise PhotoError(f'Could not get a photo ({exc.__class__.__name__}).') from exc
    raise PhotoError('No matching photo was found.')


def attach_photo(post, query):
    """Give the post a matching photo and its credit line. Does not save the post."""
    photo_id, content, credit = find_photo(query)
    post.featured_image.save(f'photo-{photo_id}-{post.slug[:50]}.jpg', ContentFile(content), save=False)
    post.content = _CREDIT_RE.sub('', post.content) + credit


# ───────── Creating drafts ─────────

def unique_slug(title):
    base = slugify(title)[:80].strip('-') or 'blog-draft'
    slug, number = base, 2
    while BlogPost.objects.filter(slug=slug).exists():
        slug, number = f'{base}-{number}', number + 1
    return slug


def _checks_duplicates(topic, config):
    return config.skip_duplicates and not topic.allow_duplicate


def _draft_category(config):
    if config.category_id:
        return config.category
    return Category.objects.get_or_create(name=DEFAULT_CATEGORY)[0]


def _draft_author(config):
    from django.contrib.auth.models import User
    author = config.author or User.objects.filter(is_superuser=True).order_by('pk').first()
    if not author:
        raise SetupError('No admin user to save as the author. Create a superuser, or pick one in '
                         'Blog automation settings.')
    return author


def _save_draft(topic, data, config):
    def field(name):
        value = data.get(name) if isinstance(data, dict) else None
        return value.strip() if isinstance(value, str) else ''

    content = clean_html(field('content_html'))
    if len(strip_tags(content)) < 600:
        raise GeneratorError('The article came back too short.')
    title = Truncator(field('title') or topic.topic).chars(200)
    plain = ' '.join(strip_tags(content.replace('<', ' <')).split())
    if _checks_duplicates(topic, config):
        others = BlogPost.objects.exclude(pk=topic.post_id).values_list('title', flat=True)
        match = find_similar(title, [t for t in others if t])
        if match:
            raise GeneratorError(f'The new headline repeats the existing blog "{match}".')

    description = field('seo_description') or plain
    post = BlogPost(
        status='draft',
        title=title,
        slug=unique_slug(title),
        excerpt=Truncator(description).chars(300),
        content=content,
        category=_draft_category(config),
        author=_draft_author(config),
        seo_title=Truncator(field('seo_title') or title).chars(70),
        meta_description=Truncator(description).chars(160),
        meta_keywords=Truncator(field('keywords')).chars(200),
        cta_heading=config.cta_heading,
        cta_subheading=config.cta_subheading,
    )
    if config.written_by:
        post.written_by = config.written_by

    topic.photo_note = ''
    topic.image_query = field('image_query')[:200]
    if topic.image:
        post.featured_image = topic.image.name
    else:
        try:
            attach_photo(post, field('image_query') or topic.topic)
        except PhotoError as exc:
            topic.photo_note = f'Draft created with a title cover. {exc}'
            post.featured_image.save(f'{post.slug}.jpg', ContentFile(make_cover(title)), save=False)

    post.save()
    return post


def local_today():
    return datetime.now(LOCAL_TZ).date()


def waiting_topics():
    """The queue: waiting topics in the order they will be written."""
    return (BlogTopic.objects
            .filter(status=BlogTopic.Status.PENDING)
            .order_by(F('scheduled_for').asc(nulls_last=True), 'pk'))


def due_topics():
    """The part of the queue that today's automatic run may write."""
    return waiting_topics().filter(Q(scheduled_for__isnull=True) | Q(scheduled_for__lte=local_today()))


def made_for(day):
    """How many drafts already count towards that day, including ones being written."""
    return BlogTopic.objects.filter(
        batch_date=day, status__in=[BlogTopic.Status.DONE, BlogTopic.Status.GENERATING]).count()


def next_open_day(config):
    """The first day, from today on, that doesn't have its full number of drafts yet."""
    day = local_today()
    while made_for(day) >= max(1, config.drafts_per_day):
        day += timedelta(days=1)
    return day


def generate_for_topic(topic, config, max_wait=120, day=None):
    """Create one draft. Returns the BlogPost, or None if another run already took the topic."""
    claimed = BlogTopic.objects.filter(pk=topic.pk, status=BlogTopic.Status.PENDING).update(
        status=BlogTopic.Status.GENERATING, generated_at=timezone.now(), batch_date=day or local_today())
    if not claimed:
        return None
    topic.refresh_from_db()
    match = topic.existing_match() if _checks_duplicates(topic, config) else None
    if match:
        # Stop before spending any Claude tokens on it.
        topic.status, topic.batch_date = BlogTopic.Status.DUPLICATE, None
        topic.last_error = f'Skipped: it repeats "{match}".'
        topic.save()
        raise GeneratorError(topic.last_error)
    try:
        system, messages = _build_messages(topic, config)
        blog = _save_draft(topic, _call_claude(system, messages, config, max_wait), config)
    except SetupError as exc:
        # Not the topic's fault: leave it waiting and don't count the attempt.
        topic.status, topic.last_error, topic.batch_date = BlogTopic.Status.PENDING, str(exc), None
        topic.save()
        raise
    except Exception as exc:
        topic.attempts += 1
        topic.status = BlogTopic.Status.FAILED if topic.attempts >= MAX_ATTEMPTS else BlogTopic.Status.PENDING
        topic.last_error, topic.batch_date = str(exc), None
        topic.save()
        logger.exception('Blog generation failed for topic %s', topic.pk)
        raise GeneratorError(str(exc)) from exc
    topic.status, topic.post, topic.last_error = BlogTopic.Status.DONE, blog, topic.photo_note
    topic.generated_at = timezone.now()
    topic.save()
    return blog


def run_in_background(job):
    """Run job in a thread so a web request can return straight away.
    Writing an article takes longer than the web server lets one request run."""
    def run():
        try:
            job()
        except GeneratorError:
            pass  # already saved on the topic as its last message
        except Exception:
            logger.exception('Background blog generation failed')
        finally:
            connection.close()
    threading.Thread(target=run, daemon=True).start()


def release_stuck_topics():
    """Release topics left behind by a run that was interrupted."""
    BlogTopic.objects.filter(
        status=BlogTopic.Status.GENERATING, generated_at__lt=timezone.now() - timedelta(minutes=30),
    ).update(status=BlogTopic.Status.PENDING, batch_date=None)


def generate_daily_drafts(pause=65, log=print):
    """Top today's drafts up to the daily number. Drafts made early for today count towards it."""
    config = BlogAutomation.load()
    if not config.enabled:
        log('Automation is switched off in the admin.')
        return []

    release_stuck_topics()
    today = local_today()
    if made_for(today) >= config.drafts_per_day:
        log("Today's drafts have already been created.")
        return []

    created, tried = [], set()
    while made_for(today) < config.drafts_per_day:
        topic = due_topics().exclude(pk__in=tried).first()
        if not topic:
            log('No more topics are due. Add topics in Admin > Blog topics.')
            break
        if tried and pause:
            time.sleep(pause)  # stay under the API's tokens-per-minute limit
        tried.add(topic.pk)
        try:
            blog = generate_for_topic(topic, config)
        except SetupError:
            raise
        except GeneratorError as exc:
            log(f'Failed: {topic.topic} ({exc})')
            continue
        if blog:
            created.append(blog)
            log(f'Draft created: {blog.title}')
    return created

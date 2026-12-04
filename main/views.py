# ✅ Use utf8_json_response as JsonResponse throughout — auto-sets ensure_ascii=False
# Do NOT re-import django.http.JsonResponse anywhere below (it would override this)
from .utils import utf8_json_response as JsonResponse

from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.http import Http404, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST
from django.conf import settings
from django.core.mail import send_mail
from django.core.cache import cache
from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger
from django.db.models import Q, Count
from django.utils import timezone
from django.utils.text import slugify
from django.utils.html import strip_tags
from urllib.parse import urlparse, parse_qs

from .turnstile import verify as turnstile_verify
from .models import Contact, ContactMessage, BlogPost, Category, Tag, Newsletter, Comment, JobVacancy, JobApplication
from .forms import NewsletterForm, CommentForm, JobApplicationForm
from .services import PropertyService
from .developer_content import get_developer_content, faq_schema_json
from .xopp_service import (
    XOPPService, get_catalog, filter_catalog, to_card, classify_property_type,
    get_available_counts, get_developers as xopp_get_developers, memo_get,
    refresh_catalog_async, property_path, get_property_page,
    developer_index, developer_path, seo_slug,
)

import json
import requests
import logging

logger = logging.getLogger(__name__)

# ── x-opperp CRM webhook ──────────────────────────────────────────────────────
XOPPERP_WEBHOOK_URL = "https://one.kif-ai.com/api/v1/integrations/webhooks/website-lead/"
XOPPERP_API_TOKEN   = "347f1b49-738f-416e-8a4f-a8fd63b27d7a"

def send_lead_to_xopperp(first_name, last_name, email, phone, message=""):
    """Send lead to x-opperp CRM. Never raises — won't break form flow."""
    payload = {
        "api_token": XOPPERP_API_TOKEN,
        "first_name": first_name or "",
        "last_name":  last_name  or "",
        "email":      email      or "",
        "phone":      phone      or "",
        "message":    message    or "",
    }
    try:
        resp = requests.post(XOPPERP_WEBHOOK_URL, json=payload, timeout=5)
        resp.raise_for_status()
        logger.info("x-opperp lead sent (status %s)", resp.status_code)
    except Exception as exc:
        logger.error("x-opperp webhook error: %s", exc)
# ─────────────────────────────────────────────────────────────────────────────
import re
import os
from dotenv import load_dotenv

load_dotenv()


# ─────────────────────────────────────────────
# ✅ FIX: Helper to normalize image URLs from API
# The remote API returns relative paths like "property_01524_bd7fsZ1.jpg"
# but your local server has no copy of those files.
# This converts them to absolute URLs pointing to the remote media server.
# ─────────────────────────────────────────────
MEDIA_BASE_URL = os.getenv("MEDIA_BASE_URL", "http://54.237.196.120")
REMOTE_MEDIA_HOST = "54.237.196.120"

def _fix_image_url(path):
    """Normalize API image paths, replacing remote IP with correct base URL."""
    if not path:
        return None
    # Replace hardcoded IP with env variable (works for both local and production)
    if REMOTE_MEDIA_HOST in path:
        return path.replace(f"http://{REMOTE_MEDIA_HOST}", MEDIA_BASE_URL)
    # If it's already an absolute URL pointing elsewhere, leave it
    if path.startswith('http'):
        return path
    # Relative path — prepend base URL
    return f"{MEDIA_BASE_URL}{path}"


def _sidebar_categories(top_n=8):
    """(all categories A-Z, the top_n busiest) for the blog sidebar.

    There are hundreds of categories and most hold a single post, so the
    sidebar shows the busiest few and tucks the full list into a collapsible
    panel - listing them all made the sidebar far longer than the posts.
    """
    categories = list(Category.objects.annotate(
        posts_count=Count('posts', filter=Q(posts__status='published'))
    ).filter(posts_count__gt=0).order_by('name'))
    top = sorted(categories, key=lambda c: (-c.posts_count, c.name))[:top_n]
    return categories, top


BLOG_POSTS_PER_PAGE = 12  # shown two per row


def blog_list(request):
    """Display blog list page with pagination and filtering"""
    # Featured posts first (they lead page 1 with a "Featured" badge), then
    # newest. The featured post used to sit in its own full-width block above
    # the list - and was left out of the list, so searches never found it.
    posts = BlogPost.objects.filter(status='published').select_related(
        'category', 'author'
    ).prefetch_related('tags').order_by('-is_featured', '-published_at')

    # Filter by category if specified
    category_slug = request.GET.get('category')
    if category_slug:
        posts = posts.filter(category__slug=category_slug)

    # Filter by tag if specified
    tag_slug = request.GET.get('tag')
    if tag_slug:
        posts = posts.filter(tags__slug=tag_slug)

    # Search functionality
    search_query = request.GET.get('q')
    if search_query:
        posts = posts.filter(
            Q(title__icontains=search_query) |
            Q(excerpt__icontains=search_query) |
            Q(content__icontains=search_query) |
            Q(tags__name__icontains=search_query)
        ).distinct()

    # Pagination
    paginator = Paginator(posts, BLOG_POSTS_PER_PAGE)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    # Sidebar data
    categories, top_categories = _sidebar_categories()

    recent_posts = BlogPost.objects.filter(status='published').order_by('-published_at')[:3]
    popular_tags = Tag.objects.annotate(
        posts_count=Count('posts', filter=Q(posts__status='published'))
    ).filter(posts_count__gt=0).order_by('-posts_count')[:10]

    context = {
        'page_obj': page_obj,
        'categories': categories,
        'top_categories': top_categories,
        'recent_posts': recent_posts,
        'popular_tags': popular_tags,
        'search_query': search_query,
        'category_slug': category_slug,
        'tag_slug': tag_slug,
        'newsletter_form': NewsletterForm(),
    }

    return render(request, 'blogs.html', context)


def blog_detail(request, slug):
    """Display individual blog post with comment functionality"""
    # Staff can open drafts too, so the admin's Preview button works before publishing.
    visible = ['published', 'draft'] if request.user.is_staff else ['published']
    post = get_object_or_404(
        BlogPost.objects.select_related('category', 'author').prefetch_related('tags'),
        slug=slug,
        status__in=visible
    )

    # Increment view count (drafts are only seen by staff previewing them)
    if post.status == 'published':
        post.increment_views()

    # Get approved comments
    comments = post.comments.filter(is_approved=True).order_by('-created_at')

    # Related posts
    related_posts = BlogPost.objects.filter(
        category=post.category,
        status='published'
    ).exclude(id=post.id)[:3]

    # Initialize comment form
    comment_form = CommentForm()
    comment_success = False

    # Handle comment form submission
    if request.method == 'POST':
        # Check if it's a comment submission
        if 'comment_submit' in request.POST:
            comment_form = CommentForm(request.POST)
            if comment_form.is_valid():
                try:
                    # Create comment but don't save to database yet
                    comment = comment_form.save(commit=False)
                    # Associate comment with the current post
                    comment.post = post
                    # Save to database
                    comment.save()

                    # Set success flag
                    comment_success = True

                    # Add success message
                    messages.success(
                        request,
                        'Thank you for your comment! It has been submitted and is awaiting approval.'
                    )

                    # Reset form after successful submission
                    comment_form = CommentForm()

                    # Redirect to prevent re-submission on refresh
                    return redirect('blog_detail', slug=slug)

                except Exception as e:
                    print(f"Error saving comment: {e}")
                    messages.error(
                        request,
                        'Sorry, there was an error submitting your comment. Please try again.'
                    )
            else:
                # Form has validation errors
                messages.error(
                    request,
                    'Please correct the errors in your comment form.'
                )

    context = {
        'post': post,
        'comments': comments,
        'related_posts': related_posts,
        'comment_form': comment_form,
        'comment_success': comment_success,
    }

    return render(request, 'blog_detail.html', context)


def blog_category(request, slug):
    """Display posts by category"""
    category = get_object_or_404(Category, slug=slug)
    posts = BlogPost.objects.filter(
        category=category,
        status='published'
    ).select_related('author').prefetch_related('tags').order_by('-is_featured', '-published_at')

    paginator = Paginator(posts, BLOG_POSTS_PER_PAGE)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    categories, top_categories = _sidebar_categories()
    context = {
        'category': category,
        'page_obj': page_obj,
        'categories': categories,
        'top_categories': top_categories,
    }

    return render(request, 'blogs.html', context)


def blog_tag(request, slug):
    """Display posts by tag"""
    tag = get_object_or_404(Tag, slug=slug)
    posts = BlogPost.objects.filter(
        tags=tag,
        status='published'
    ).select_related('category', 'author').prefetch_related('tags').order_by('-is_featured', '-published_at')

    paginator = Paginator(posts, BLOG_POSTS_PER_PAGE)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    categories, top_categories = _sidebar_categories()
    context = {
        'tag': tag,
        'page_obj': page_obj,
        'categories': categories,
        'top_categories': top_categories,
        'popular_tags': Tag.objects.annotate(
            posts_count=Count('posts', filter=Q(posts__status='published'))
        ).filter(posts_count__gt=0).order_by('-posts_count')[:10],
    }

    return render(request, 'blogs.html', context)


@require_POST
def newsletter_subscribe(request):
    """Handle newsletter subscription via AJAX"""
    try:
        form = NewsletterForm(request.POST)
        if form.is_valid():
            email = form.cleaned_data['email']
            newsletter, created = Newsletter.objects.get_or_create(
                email=email,
                defaults={'is_active': True}
            )

            if created:
                return JsonResponse({
                    'success': True,
                    'message': 'Thank you for subscribing to our newsletter!'
                }, json_dumps_params={'ensure_ascii': False})
            elif not newsletter.is_active:
                newsletter.is_active = True
                newsletter.save()
                return JsonResponse({
                    'success': True,
                    'message': 'Your subscription has been reactivated!'
                }, json_dumps_params={'ensure_ascii': False})
            else:
                return JsonResponse({
                    'success': False,
                    'message': 'You are already subscribed to our newsletter.'
                }, json_dumps_params={'ensure_ascii': False})
        else:
            return JsonResponse({
                'success': False,
                'message': 'Please enter a valid email address.'
            }, json_dumps_params={'ensure_ascii': False})
    except Exception as e:
        print(f"Newsletter subscription error: {e}")
        return JsonResponse({
            'success': False,
            'message': 'Sorry, there was an error processing your subscription. Please try again.'
        }, json_dumps_params={'ensure_ascii': False})


def blog_search(request):
    """Handle blog search functionality"""
    query = request.GET.get('q', '').strip()
    posts = BlogPost.objects.none()

    if query:
        posts = BlogPost.objects.filter(
            Q(title__icontains=query) |
            Q(excerpt__icontains=query) |
            Q(content__icontains=query) |
            Q(tags__name__icontains=query) |
            Q(category__name__icontains=query),
            status='published'
        ).distinct().select_related('category', 'author').prefetch_related('tags')

    paginator = Paginator(posts, BLOG_POSTS_PER_PAGE)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    context = {
        'page_obj': page_obj,
        'search_query': query,
        'results_count': posts.count(),
        'categories': Category.objects.annotate(
            posts_count=Count('posts', filter=Q(posts__status='published'))
        ).filter(posts_count__gt=0),
        'popular_tags': Tag.objects.annotate(
            posts_count=Count('posts', filter=Q(posts__status='published'))
        ).filter(posts_count__gt=0).order_by('-posts_count')[:10],
    }

    return render(request, 'blog_search.html', context)


API_BASE = os.getenv("MICROSERVICE_API")


def index(request):
    """Homepage - properties loaded dynamically via JavaScript"""
    context = {
        'MICROSERVICE_API': settings.MICROSERVICE_API,
    }
    return render(request, 'index.html', context)


def exclusive(request):
    return render(request, 'properties/exclusive_list.html')


def extract_page_number(url):
    if not url:
        return None
    try:
        from urllib.parse import urlparse, parse_qs
        query = urlparse(url).query
        page = parse_qs(query).get('page', [None])[0]
        return page
    except Exception as e:
        print(f"Pagination extraction error: {e}")
        return None


def _properties_page(filters, page=1, per_page=12, cached_only=False):
    """Filter the cached catalog and build one page of cards.

    Returns the payload shape the frontend expects, or None when the catalog
    is unavailable. Never blocks on the partner API (see get_available_counts).
    """
    catalog = get_catalog(cached_only=cached_only)
    if not catalog:
        return None

    matched = filter_catalog(catalog, filters)

    per_page = max(1, min(int(per_page or 12), 100))
    count = len(matched)
    last_page = max(1, -(-count // per_page))
    page = min(max(1, int(page or 1)), last_page)
    start = (page - 1) * per_page
    cards = [to_card(p) for p in matched[start:start + per_page]]

    avail_counts = get_available_counts([c['id'] for c in cards])
    for c in cards:
        c['available_units'] = avail_counts.get(c['id'])

    base_url = '/api/properties/filter/'
    return {
        'results': cards,
        'count': count,
        'current_page': page,
        'last_page': last_page,
        'next_page_url': f'{base_url}?page={page + 1}' if page < last_page else None,
        'previous_page_url': f'{base_url}?page={page - 1}' if page > 1 else None,
    }


def properties(request):
    """Properties page. The first page of results is embedded in the HTML so a
    new visitor sees listings without waiting for an extra API round-trip;
    JavaScript takes over for filtering and pagination."""
    # ?page= is never read here - the first page is always what gets rendered,
    # so /properties/?page=2, ?page=5 and ?page=99 all served byte-identical
    # listings under distinct URLs. Collapse them onto the canonical URL
    # rather than leaving an unbounded set of duplicates crawlable. Other
    # query params (?city=, ?district=) are preserved.
    if 'page' in request.GET:
        params = request.GET.copy()
        params.pop('page')
        query = params.urlencode()
        return redirect(f'{request.path}?{query}' if query else request.path,
                        permanent=True)

    initial_json = None
    # Only pre-render the default view; URL-filtered views (?city=…) are fetched by JS.
    if not (request.GET.get('city') or request.GET.get('district')):
        try:
            # cached_only: a cold cache must render an empty page (JS falls back
            # to the API), never block the request on a 30s+ catalog rebuild
            payload = memo_get(
                'initial_props_residential_p1',
                lambda: _properties_page({'property_type': 'residential'}, 1, 12, cached_only=True),
                ttl=120,
            )
            if payload:
                # '</' → '<\/' so a title can never close the embedding <script> tag
                initial_json = json.dumps(
                    {'status': True, 'data': payload}, ensure_ascii=False
                ).replace('</', '<\\/')
        except Exception as e:
            logger.warning(f"Initial properties pre-render failed: {e}")

    return render(request, 'properties.html', {
        'properties': [],
        'total_count': 0,
        'properties_error': None,
        'MICROSERVICE_API': settings.MICROSERVICE_API,
        'initial_properties_json': initial_json,
    })


PROPERTY_DIRECTORY_PER_PAGE = 150


def property_directory(request):
    """/properties/all/ — plain, server-rendered links to every property.

    The main listing draws its cards with JavaScript, so crawlers could only
    reach property pages through the sitemap ("orphaned pages"). This A–Z
    index gives each one a normal internal link.
    """
    catalog = get_catalog(cached_only=True)
    if not catalog:
        # Cold cache: tell crawlers to come back rather than index an empty page.
        response = render(request, 'property_directory.html', {'page_obj': None})
        response.status_code = 503
        response['Retry-After'] = '3600'
        return response

    entries = sorted(
        (
            {
                'title': p['title'] or 'Property',
                'url': property_path(p),
                'location': ', '.join(x for x in (p['district'], p['city']) if x),
                'developer': p['developer_name'],
            }
            for p in catalog if p.get('id')
        ),
        key=lambda e: e['title'].lower(),
    )
    paginator = Paginator(entries, PROPERTY_DIRECTORY_PER_PAGE)
    try:
        page_obj = paginator.page(request.GET.get('page') or 1)
    except (EmptyPage, PageNotAnInteger):
        raise Http404("No such page")

    return render(request, 'property_directory.html', {
        'page_obj': page_obj,
        'total': paginator.count,
    })


def property_redirect(request, property_id):
    """
    Redirect old /property/ID/ URLs to new /property/slug-ID/ format
    """
    result = XOPPService.get_property(property_id)
    if result['success']:
        slug = seo_slug(result['data'].get('title'))
        return redirect('property_detail', slug=slug, pk=property_id, permanent=True)

    return redirect('property_detail', slug='property', pk=property_id, permanent=True)


def _clean_description_html(raw_html):
    """Strip editor markup/inline styles from an API description, re-paragraphed."""
    if not raw_html:
        return ''
    raw_html = re.sub(r'style\s*=\s*["\'][^"\']*["\']?', '', raw_html, flags=re.IGNORECASE | re.DOTALL)
    clean_text = strip_tags(raw_html)
    clean_text = re.sub(r'\s+', ' ', clean_text).strip()

    sentences = re.split(r'(?<=[.!?])\s+', clean_text)
    paragraphs = []
    for i in range(0, len(sentences), 3):
        para_text = ' '.join(sentences[i:i + 3]).strip()
        if para_text:
            paragraphs.append(f'<p>{para_text}</p>')
    return '\n'.join(paragraphs)


def _map_unit_for_template(u):
    """Map an X-OPP unit object to the shape unit_detail/property_detail expect."""
    label = u.get('bedroom_label') or ''
    if not label and u.get('bedrooms') is not None:
        label = 'Studio' if u['bedrooms'] == 0 else str(u['bedrooms'])
    rooms_text = 'Studio' if label.lower() == 'studio' else (f"{label} Bedroom" if label else '')
    unit_type = f"Unit {u['unit_no']}" if u.get('unit_no') else (rooms_text or 'Unit')
    return {
        'id': u.get('id'),
        'unit_type': {'en': unit_type},
        'rooms': {'en': rooms_text or label},
        'min_price': u.get('price'),
        'min_area': u.get('area'),
        'floor_no': u.get('floor_no'),
        'bathrooms': u.get('bathrooms'),
        'view': u.get('view'),
        'status': u.get('status'),
        'unit_image': u.get('unit_image'),
        'floor_plan_image': u.get('floor_plan_image'),
        'description': '',
    }


def _fmt_price_short(v):
    """866000 -> '866K', 2298000 -> '2.3M'."""
    if not v:
        return None
    if v >= 1_000_000:
        s = f"{v / 1_000_000:.1f}".rstrip('0').rstrip('.')
        return f"{s}M"
    if v >= 1_000:
        return f"{round(v / 1_000)}K"
    return f"{v:,.0f}"


def _group_units(units, main_type='Apartment', property_title=''):
    """Group raw X-OPP units by bedroom label into summary cards with ranges."""
    groups = {}
    for u in units:
        label = (u.get('bedroom_label') or '').strip()
        if not label and u.get('bedrooms') is not None:
            label = 'Studio' if u['bedrooms'] == 0 else str(u['bedrooms'])
        if not label:
            label = 'Other'

        g = groups.setdefault(label, {'raw_units': [], 'prices': [], 'areas': []})
        g['raw_units'].append(u)
        if u.get('price'):
            g['prices'].append(u['price'])
        if u.get('area'):
            g['areas'].append(u['area'])

    def sort_key(label):
        low = label.lower()
        if low == 'studio':
            return 0.0
        try:
            return float(label)
        except ValueError:
            return 999.0

    result = []
    for label in sorted(groups, key=sort_key):
        g = groups[label]
        prices, areas = g['prices'], g['areas']

        if prices:
            lo, hi = _fmt_price_short(min(prices)), _fmt_price_short(max(prices))
            price_range = f"AED {lo}" if lo == hi else f"AED {lo} – {hi}"
        else:
            price_range = 'Price on request'

        if areas:
            lo, hi = min(areas), max(areas)
            area_range = f"{lo:,.0f}" if lo == hi else f"{lo:,.0f} – {hi:,.0f}"
        else:
            area_range = None

        display_label = label if sort_key(label) in (0.0, 999.0) else f"{label} Bedroom"
        group_title = f"{display_label} {main_type}".strip()
        bed_label = 'Studio' if display_label == 'Studio' else f"{label} Bed"

        mapped_units = []
        for u in sorted(g['raw_units'], key=lambda x: (x.get('price') is None, x.get('price') or 0)):
            m = _map_unit_for_template(u)
            m['unit_no'] = u.get('unit_no') or ''
            m['price_display'] = f"{u['price']:,.0f} AED" if u.get('price') else 'On request'
            m['price_short'] = f"AED {_fmt_price_short(u['price'])}" if u.get('price') else 'On request'
            m['area_display'] = f"{u['area']:,.0f} sq.ft" if u.get('area') else '—'
            m['bed_label'] = bed_label
            status = (u.get('status') or '').lower()
            m['status'] = status
            m['status_display'] = status.title() if status in ('available', 'reserved', 'sold') else ''
            unit_ref = u.get('unit_no') or u.get('id')
            m['wa_text'] = (
                f"Hi, I'm interested in {property_title} - {group_title}, "
                f"Unit {unit_ref} ({m['price_display']}). Please share more details."
            )
            mapped_units.append(m)

        result.append({
            'label': display_label,
            'title': group_title,
            'count': len(mapped_units),
            'available_count': sum(
                1 for u in g['raw_units'] if (u.get('status') or '').lower() == 'available'
            ),
            'price_range': price_range,
            'area_range': area_range,
            'units': mapped_units,
        })
    return result


def _map_property_for_template(prop, units=None):
    """Map an X-OPP property detail object to the nested shape the templates use."""
    title = prop.get('title') or 'Property'
    return {
        'id': prop.get('id'),
        'slug': seo_slug(title),
        'title': {'en': title},
        'description': {'en': _clean_description_html(prop.get('description'))},
        'cover': prop.get('cover') or '',
        'property_images': [{'image': url} for url in (prop.get('images') or [])[:20]],
        'city': {'name': {'en': prop.get('city') or ''}},
        'district': {'name': {'en': prop.get('district') or ''}},
        'developer': {'name': prop.get('developer_name') or '', 'description': ''},
        'property_type': {'name': {'en': prop.get('property_type') or ''}},
        'low_price': prop.get('price_from'),
        'min_area': prop.get('area_from'),
        'max_area': prop.get('area_to'),
        'latitude': prop.get('latitude'),
        'longitude': prop.get('longitude'),
        'completion_rate': prop.get('completion_rate') or 0,
        'delivery_date': prop.get('delivery_date') or '',
        'residential_units': prop.get('residential_units') or 0,
        'sales_status': {'name': {'en': prop.get('sales_status_name') or 'Available'}},
        'facilities': [{'name': {'en': a}} for a in (prop.get('amenities') or [])],
        'payment_plans': [
            {'name': {'en': pl.get('name') or 'Payment Plan'}, **pl}
            for pl in (prop.get('payment_plans') or [])
        ],
        # 'grouped_apartments' used to map every unit a second time here; no
        # template reads it (unit_groups below is what renders), and
        # property_detail still setdefault()s it to [] for safety.
        'unit_groups': _group_units(
            units or [],
            main_type=(prop.get('property_type') or 'Apartment').split(',')[0].strip() or 'Apartment',
            property_title=title,
        ),
        'property_units': [],
    }


def property_detail(request, slug, pk):
    """
    Display property details using slug in URL but pk (ID) for the X-OPP API call.
    URL format: /property/luxury-villa-palm-jumeirah-2376/
    """
    # Detail + units together, served from a week-long cache that refreshes in
    # the background (see get_property_page) - a cold page used to take 3-6 s.
    result = get_property_page(pk)
    if not result['success']:
        # 404 only when X-OPP says the property is gone (Google drops it);
        # outages and rate limits are 503 so a live listing is never de-indexed.
        return render(request, "property_detail.html", {
            "property_error": result['error'] or "Property not found or API error."
        }, status=404 if result.get('not_found') else 503)

    raw = result['data']['property']
    units = result['data']['units'] if raw.get('units_count') else []
    prop = _map_property_for_template(raw, units)

    title = prop['title']['en']
    correct_slug = prop['slug']

    # Only redirect if slugs are different
    if correct_slug != slug:
        return redirect('property_detail', slug=correct_slug, pk=pk, permanent=True)

    # Get district name
    district_name = prop.get('district', {}).get('name', {}).get('en', '')

    # Generate meta title
    combined_title_length = len(title) + len(district_name) + 13
    id_suffix = f" #{pk}"

    if combined_title_length >= 55:
        meta_title = f"{title} - | {district_name}{id_suffix}"
    elif combined_title_length >= 30:
        meta_title = f"{title} - | {district_name} - KIF Realty{id_suffix}"
    else:
        meta_title = f"{title} - | {district_name} - KIF Realty - Dubai{id_suffix}"

    if len(meta_title) > 64:
        available_length = 64 - len(id_suffix)
        meta_title = meta_title[:available_length].rsplit(' ', 1)[0] + id_suffix

    # Ensure lists exist
    prop.setdefault("property_images", [])
    prop.setdefault("facilities", [])
    prop.setdefault("grouped_apartments", [])
    prop.setdefault("payment_plans", [])
    prop.setdefault("property_units", [])

    # Limit images
    if len(prop["property_images"]) > 20:
        prop["property_images"] = prop["property_images"][:20]

    # Ensure slug is in property object for the template
    prop['slug'] = correct_slug

    return render(request, "property_detail.html", {
        "property": prop,
        "meta_title": meta_title
    })


def unit_detail(request, property_slug, property_id, unit_id):
    """
    Display unit details.
    URL format: /property/luxury-villa-2376/unit/123/
    """

    page = get_property_page(property_id)  # same cached detail + units as the property page
    units = page['data']['units'] if page['success'] else []
    unit = next((u for u in units if str(u.get('id')) == str(unit_id)), None)

    if not unit:
        return render(request, "unit_detail.html", {
            "unit_error": f"Unit #{unit_id} not found. Please contact us for availability."
        })

    if page['success']:
        property_obj = _map_property_for_template(page['data']['property'])
    else:
        fallback_slug = property_slug if (property_slug and property_slug != 'property') else f"property-{property_id}"
        property_obj = {
            "id": property_id,
            "slug": fallback_slug,
            "title": {"en": "Property Details"},
            "district": {"name": {"en": "Dubai"}},
            "city": {"name": {"en": "Dubai"}},
            "developer": {"name": "Developer"},
            "facilities": [],
            "payment_plans": [],
            "delivery_date": None,
            "sales_status": {"name": {"en": "Available"}},
            "residential_units": 0,
            "completion_rate": 0,
            "cover": ""
        }

    return render(request, "unit_detail.html", {
        "unit": _map_unit_for_template(unit),
        "property": property_obj
    })


def model1(request):
    return render(request, 'model1.html')


def about(request):
    return render(request, 'about.html')


def basenw(request):
    return render(request, 'basenew.html')


def careers(request):
    """Careers page listing all active job vacancies"""
    vacancies = JobVacancy.objects.filter(is_active=True)

    department = request.GET.get('department', '')
    if department:
        vacancies = vacancies.filter(department=department)

    departments = (
        JobVacancy.objects.filter(is_active=True)
        .values_list('department', flat=True)
        .distinct()
    )
    department_choices = [
        (value, label) for value, label in JobVacancy.DEPARTMENT_CHOICES
        if value in departments
    ]

    context = {
        'vacancies': vacancies,
        'department_choices': department_choices,
        'selected_department': department,
    }
    return render(request, 'careers.html', context)


def career_detail(request, slug):
    """Job vacancy detail page with application form"""
    vacancy = get_object_or_404(JobVacancy, slug=slug, is_active=True)

    if request.method == 'POST':
        if not vacancy.is_open:
            messages.error(request, 'Sorry, applications for this position are closed.')
            return redirect('career_detail', slug=vacancy.slug)

        form = JobApplicationForm(request.POST, request.FILES)
        if form.is_valid():
            application = form.save(commit=False)
            application.vacancy = vacancy
            application.save()
            messages.success(
                request,
                'Thank you for applying! Our HR team will review your application and get back to you soon.'
            )
            return redirect('career_detail', slug=vacancy.slug)
        else:
            messages.error(request, 'Please correct the errors below and try again.')
    else:
        form = JobApplicationForm()

    related_vacancies = (
        JobVacancy.objects.filter(is_active=True)
        .exclude(pk=vacancy.pk)[:3]
    )

    context = {
        'vacancy': vacancy,
        'form': form,
        'related_vacancies': related_vacancies,
    }
    return render(request, 'career_detail.html', context)


def blogs(request):
    return render(request, 'blogs.html')


def contact(request):
    """Contact us page"""
    if request.method == 'POST':
        name = request.POST.get('name')
        email = request.POST.get('email')
        phone = request.POST.get('phone')
        subject = request.POST.get('subject')
        message_text = request.POST.get('message')

        contact_message = ContactMessage.objects.create(
            name=name,
            email=email,
            phone=phone,
            subject=subject,
            message=message_text
        )

        # Send lead to x-opperp CRM
        parts = (name or "").strip().split(" ", 1)
        send_lead_to_xopperp(parts[0], parts[1] if len(parts) > 1 else "", email, phone, message_text)

        messages.success(request, 'Thank you for your message! We will get back to you soon.')
        return redirect('contact')

    return render(request, 'contact.html')


@csrf_exempt
@require_http_methods(["POST"])
def subscribe_newsletter(request):
    """Subscribe to newsletter"""
    try:
        data = json.loads(request.body)
        email = data.get('email')

        if not email:
            return JsonResponse({'success': False, 'error': 'Email is required'}, json_dumps_params={'ensure_ascii': False})

        newsletter, created = Newsletter.objects.get_or_create(
            email=email,
            defaults={'is_active': True}
        )

        if created:
            return JsonResponse({'success': True, 'message': 'Successfully subscribed to newsletter!'}, json_dumps_params={'ensure_ascii': False})
        else:
            return JsonResponse({'success': False, 'error': 'Email already subscribed'}, json_dumps_params={'ensure_ascii': False})

    except Exception as e:
        return JsonResponse({'success': False, 'error': 'An error occurred'}, json_dumps_params={'ensure_ascii': False})


@require_http_methods(["GET"])
def search_properties_api(request):
    """API endpoint for property search (X-OPP catalog, title match)"""
    query = request.GET.get('q', '')
    catalog = get_catalog(cached_only=True)

    if not catalog:
        refresh_catalog_async()
        return JsonResponse({
            'success': False,
            'warming': True,
            'error': 'Unable to fetch properties. Please try again later.'
        }, json_dumps_params={'ensure_ascii': False})

    matched = filter_catalog(catalog, {'title': query}) if query else catalog
    return JsonResponse({
        'success': True,
        'properties': [to_card(p) for p in matched[:50]],
        'total': len(matched)
    }, json_dumps_params={'ensure_ascii': False})


@csrf_exempt
@require_http_methods(["POST"])
def filter_properties_api(request):
    """Property filtering over the X-OPP catalog (server-side, cached)."""
    try:
        data = json.loads(request.body)

        filters = {}
        string_fields = ['property_type', 'city', 'district', 'unit_type', 'rooms',
                         'sales_status', 'title', 'developer', 'developer_exact', 'property_status']
        for field in string_fields:
            value = data.get(field)
            if value and str(value).strip():
                filters[field] = str(value).strip()

        numeric_fields = ['low_price', 'min_price', 'max_price', 'min_area', 'max_area']
        for field in numeric_fields:
            value = data.get(field)
            if value and (isinstance(value, (int, float)) and value > 0):
                filters[field] = value

        # delivery_year: an int (2029) or a string like "2029" / "2030+" (that year or later)
        delivery = str(data.get('delivery_year') or '').strip()
        if re.fullmatch(r'\d{4}\+?', delivery):
            filters['delivery_year'] = delivery

        # page comes as a query param (?page=N) or in the body; page size from limit
        try:
            page = max(1, int(request.GET.get('page') or data.get('page') or 1))
        except (TypeError, ValueError):
            page = 1
        try:
            per_page = int(data.get('limit') or data.get('page_size') or 12)
        except (TypeError, ValueError):
            per_page = 12

        # cached_only: never rebuild the catalog inline (a 30s+ walk of the
        # partner API would hit the gunicorn timeout and 502 every visitor).
        # A cold cache triggers a background refresh; the client retries.
        payload = _properties_page(filters, page, per_page, cached_only=True)
        if payload is None:
            refresh_catalog_async()
            return JsonResponse({
                'status': False,
                'warming': True,
                'error': 'Property catalog is refreshing, please retry shortly.'
            }, json_dumps_params={'ensure_ascii': False})

        return JsonResponse({'status': True, 'data': payload}, json_dumps_params={'ensure_ascii': False})

    except json.JSONDecodeError:
        return JsonResponse({
            'status': False,
            'error': 'Invalid JSON data'
        }, status=400, json_dumps_params={'ensure_ascii': False})
    except Exception as e:
        print(f"Filter API error: {e}")
        return JsonResponse({
            'status': False,
            'error': 'An error occurred while filtering properties'
        }, status=500, json_dumps_params={'ensure_ascii': False})


def contact_view(request):
    return render(request, 'contact.html')


@require_http_methods(["POST"])
def contact_submit(request):
    """Handle contact form submission"""
    try:
        ok, error = turnstile_verify(request)
        if not ok:
            messages.error(request, error)
            return redirect('contact')

        first_name = request.POST.get('firstName', '').strip()
        last_name = request.POST.get('lastName', '').strip()
        email = request.POST.get('email', '').strip()
        phone = request.POST.get('phone', '').strip()

        if not all([first_name, last_name, email, phone]):
            messages.error(request, 'Please fill in all required fields.')
            return redirect('contact')

        investment_budget = request.POST.get('investmentBudget', '')
        investment_type = request.POST.get('investmentType', '')
        preferred_location = request.POST.get('preferredLocation', '')
        timeline = request.POST.get('timeline', '')
        message = request.POST.get('message', '')
        property_interests = request.POST.getlist('propertyInterest')

        contact = Contact.objects.create(
            first_name=first_name,
            last_name=last_name,
            email=email,
            phone=phone,
            investment_budget=investment_budget,
            investment_type=investment_type,
            preferred_location=preferred_location,
            timeline=timeline,
            message=message,
            property_interests=', '.join(property_interests) if property_interests else ''
        )

        try:
            send_notification_email(contact)
        except Exception as e:
            print(f"Email notification failed: {e}")

        # Send lead to x-opperp CRM
        try:
            send_lead_to_xopperp(first_name, last_name, email, phone, message)
        except Exception as e:
            print(f"CRM webhook failed: {e}")

        messages.success(request, 'Thank you for your inquiry! Our team will contact you within 24 hours.')
        return redirect('contact')

    except Exception as e:
        print(f"Contact form error: {e}")
        messages.error(request, 'An error occurred while submitting your inquiry. Please try again.')
        return redirect('contact')


@csrf_exempt
@require_http_methods(["POST"])
def contact_submit_ajax(request):
    """Handle AJAX contact form submission"""
    try:
        if request.content_type == 'application/json':
            data = json.loads(request.body)
        else:
            data = request.POST

        ok, error = turnstile_verify(request, data.get('cf-turnstile-response', ''))
        if not ok:
            return JsonResponse({
                'success': False,
                'message': error
            }, status=400, json_dumps_params={'ensure_ascii': False})

        first_name = data.get('firstName', '').strip()
        last_name = data.get('lastName', '').strip()
        email = data.get('email', '').strip()
        phone = data.get('phone', '').strip()

        if not all([first_name, last_name, email, phone]):
            return JsonResponse({
                'success': False,
                'message': 'Please fill in all required fields.'
            }, status=400, json_dumps_params={'ensure_ascii': False})

        investment_budget = data.get('investmentBudget', '')
        investment_type = data.get('investmentType', '')
        preferred_location = data.get('preferredLocation', '')
        timeline = data.get('timeline', '')
        message = data.get('message', '')

        if isinstance(data.get('propertyInterest'), list):
            property_interests = data.get('propertyInterest', [])
        else:
            property_interests = data.getlist('propertyInterest') if hasattr(data, 'getlist') else []

        contact = Contact.objects.create(
            first_name=first_name,
            last_name=last_name,
            email=email,
            phone=phone,
            investment_budget=investment_budget,
            investment_type=investment_type,
            preferred_location=preferred_location,
            timeline=timeline,
            message=message,
            property_interests=', '.join(property_interests) if property_interests else ''
        )

        try:
            send_notification_email(contact)
        except Exception as e:
            print(f"Email notification failed: {e}")

        # Send lead to x-opperp CRM
        try:
            send_lead_to_xopperp(first_name, last_name, email, phone, message)
        except Exception as e:
            print(f"CRM webhook failed: {e}")

        return JsonResponse({
            'success': True,
            'message': 'Thank you for your inquiry! Our team will contact you within 24 hours.',
            'contact_id': contact.id
        }, json_dumps_params={'ensure_ascii': False})

    except Exception as e:
        print(f"AJAX Contact form error: {e}")
        return JsonResponse({
            'success': False,
            'message': 'An error occurred while submitting your inquiry. Please try again.'
        }, status=500, json_dumps_params={'ensure_ascii': False})


def send_notification_email(contact):
    """Send notification email to admin and confirmation to user"""

    admin_subject = f"New Contact Inquiry from {contact.full_name}"
    admin_message = f"""
    New contact inquiry received:
    
    Name: {contact.full_name}
    Email: {contact.email}
    Phone: {contact.phone}
    
    Investment Details:
    Budget: {contact.get_investment_budget_display() if contact.investment_budget else 'Not specified'}
    Type: {contact.get_investment_type_display() if contact.investment_type else 'Not specified'}
    Location: {contact.get_preferred_location_display() if contact.preferred_location else 'Not specified'}
    Timeline: {contact.get_timeline_display() if contact.timeline else 'Not specified'}
    
    Property Interests: {contact.property_interests or 'None specified'}
    
    Message: {contact.message or 'No additional message'}
    
    Submitted: {contact.created_at.strftime('%Y-%m-%d %H:%M:%S')}
    """

    if hasattr(settings, 'ADMIN_EMAIL'):
        send_mail(
            admin_subject,
            admin_message,
            settings.DEFAULT_FROM_EMAIL,
            [settings.ADMIN_EMAIL],
            fail_silently=True,
        )

    user_subject = "Thank you for contacting KIF Realty"
    user_message = f"""
    Dear {contact.first_name},
    
    Thank you for your interest in Dubai real estate investment. We have received your inquiry and our RERA-certified experts will contact you within 24 hours.
    
    Your Inquiry Details:
    - Investment Budget: {contact.get_investment_budget_display() if contact.investment_budget else 'Not specified'}
    - Investment Type: {contact.get_investment_type_display() if contact.investment_type else 'Not specified'}
    - Preferred Location: {contact.get_preferred_location_display() if contact.preferred_location else 'Not specified'}
    - Timeline: {contact.get_timeline_display() if contact.timeline else 'Not specified'}
    
    In the meantime, feel free to reach out directly:

    📞 +971 567655599
    📧 info@kifrealty.com
    💬 WhatsApp: https://wa.me/+971569599966

    Best regards,
    KIF Realty Team
    """

    send_mail(
        user_subject,
        user_message,
        settings.DEFAULT_FROM_EMAIL,
        [contact.email],
        fail_silently=True,
    )


@require_POST
@csrf_exempt
def submit_comment_ajax(request, slug):
    """Handle comment submission via AJAX"""
    try:
        post = get_object_or_404(BlogPost, slug=slug, status='published')

        form = CommentForm(request.POST)
        if form.is_valid():
            comment = form.save(commit=False)
            comment.post = post
            comment.save()

            return JsonResponse({
                'success': True,
                'message': 'Thank you for your comment! It has been submitted and is awaiting approval.',
                'comment_count': post.comments.filter(is_approved=True).count()
            }, json_dumps_params={'ensure_ascii': False})
        else:
            return JsonResponse({
                'success': False,
                'message': 'Please correct the errors in your form.',
                'errors': form.errors
            }, json_dumps_params={'ensure_ascii': False})
    except Exception as e:
        print(f"Comment submission error: {e}")
        return JsonResponse({
            'success': False,
            'message': 'Sorry, there was an error submitting your comment. Please try again.'
        }, json_dumps_params={'ensure_ascii': False})


# ─────────────────────────────────────────────
# ✅ FIXED: cities_api — fallback to hardcoded UAE cities when microservice is down
# ─────────────────────────────────────────────
def _build_cities_list():
    catalog = get_catalog()

    cities = {}
    for p in catalog:
        city = p['city'].strip()
        if not city:
            continue
        districts = cities.setdefault(city, set())
        if p['district'].strip():
            districts.add(p['district'].strip())

    if not cities:
        cities = {c: set() for c in [
            'Dubai', 'Abu Dhabi', 'Sharjah', 'Ajman',
            'Ras Al Khaimah', 'Fujairah', 'Umm Al Quwain',
        ]}

    return [
        {
            'id': i,
            'name': {'en': city},
            'districts': [{'name': {'en': d}} for d in sorted(districts)],
        }
        for i, (city, districts) in enumerate(sorted(cities.items()), start=1)
    ]


@csrf_exempt
@require_http_methods(["GET"])
def cities_api(request):
    """Cities with districts, derived from the X-OPP catalog.

    Response is double-wrapped ({data: {status, data}}) because the frontend
    checks result.data.status / result.data.data.
    """
    try:
        cities_list = memo_get('cities_list', _build_cities_list, ttl=300)

        payload = {'status': True, 'data': cities_list}
        resp = JsonResponse({
            'status': True,
            'data': payload
        }, json_dumps_params={'ensure_ascii': False})
        resp['Cache-Control'] = 'public, max-age=600'
        return resp

    except Exception as e:
        print(f"Cities API error: {e}")
        return JsonResponse({'status': False, 'error': str(e)}, status=500, json_dumps_params={'ensure_ascii': False})


# ─────────────────────────────────────────────
# ✅ FIXED: developers_api — unwraps nested response { data: { data: [...] } }
#    and falls back gracefully when microservice is down
# ─────────────────────────────────────────────
def _xopp_developers_response():
    """JSON response of _developers_with_counts(), or None if it's unavailable."""
    data = _developers_with_counts()
    if data is None:
        return None
    return JsonResponse({'status': True, 'data': data}, json_dumps_params={'ensure_ascii': False})


def _developers_with_counts():
    """Developers from the partner /developers/ endpoint, enriched with the
    number of catalog projects per developer. None if the endpoint is down.

    Cached-only: a cold cache triggers a background refresh instead of walking
    the partner API inline (which would hit the gunicorn timeout)."""
    devs = xopp_get_developers(cached_only=True)
    if not devs:
        refresh_catalog_async()
        return None

    # Case-insensitive, like the developer page's filter: the catalog spells
    # some names inconsistently ("Azizi" / "azizi"), and an exact match made
    # the card count lower than the listings the developer page shows.
    from collections import Counter
    counts = Counter(
        p['developer_name'].strip().lower() for p in get_catalog(cached_only=True) if p['developer_name'].strip()
    )

    data = [{
        'id': d.get('id'),
        'name': d.get('name') or '',
        'slug': d.get('slug') or '',
        'logo': d.get('logo') or '',
        'website': d.get('website') or '',
        'email': d.get('email') or '',
        'phone': d.get('phone') or '',
        'location': d.get('address') or 'Dubai, UAE',
        'overview': d.get('overview') or '',
        'projects_count': counts.get((d.get('name') or '').strip().lower(), 0),
        'url': developer_path(d.get('name') or ''),  # clean /developers/<slug>/
    } for d in devs if d.get('name')]

    return data


@csrf_exempt
@require_http_methods(["GET"])
def developers_api(request):
    """Developers list from the X-OPP partner API (catalog-derived fallback)."""
    try:
        resp = _xopp_developers_response()
        if resp:
            resp['Cache-Control'] = 'public, max-age=600'
            return resp

        names = sorted({p['developer_name'].strip() for p in get_catalog(cached_only=True) if p['developer_name'].strip()})
        if names:
            return JsonResponse({
                'status': True,
                'data': [{'name': n} for n in names]
            }, json_dumps_params={'ensure_ascii': False})

        return developers_from_properties(request)

    except Exception as e:
        print(f"Developers API error: {e}")
        return developers_from_properties(request)  # always fall back, never 500


# Landing pages
def retail(request):
    return render(request, 'landingpages/retail.html')

def second(request):
    return render(request, 'landingpages/second.html')

def commercial(request):
    return render(request, 'landingpages/commercial.html')

def luxury(request):
    return render(request, 'landingpages/luxury.html')

def beach(request):
    return render(request, 'landingpages/beach.html')

def offplan(request):
    return render(request, 'landingpages/offplan.html')

def labour(request):
    return render(request, 'landingpages/labour.html')

def warehouse(request):
    return render(request, 'landingpages/warehouse.html')

def plots(request):
    return render(request, 'landingpages/plots.html')

def mansions(request):
    return render(request, 'landingpages/mansions.html')

def office_space(request):
    return render(request, 'landingpages/office-space.html')


def privacy(request):
    return render(request, 'privacy_policy.html')

def terms(request):
    return render(request, 'terms.html')

def rera(request):
    return render(request, 'rera.html')


def robots_txt(request):
    content = (
        "User-agent: *\n"
        "Disallow: /admin/\n"
        "Allow: /\n"
        "Sitemap: https://kifrealty.com/sitemap.xml\n"
    )
    return HttpResponse(content, content_type="text/plain")


def custom_404(request, exception):
    """Custom 404 error handler"""
    return render(request, '404.html', status=404)

def preview_404(request):
    """Preview the 404 page during development"""
    return render(request, '404.html', status=404)

DEVELOPERS_PER_PAGE = 24


TITLE_MAX = 60  # Google cuts titles off at roughly 60 characters


def _developer_title(name):
    """Page title for a developer, never longer than TITLE_MAX.

    The old "{name} | KIF Realty – Dubai Developer Properties" added 46
    characters, so most developer titles ran past 60 and an SEO crawl flagged
    them. Use the most descriptive suffix that fits; shorten very long names.
    """
    name = ' '.join((name or '').split())
    for suffix in (' Projects in Dubai | KIF Realty', ' | KIF Realty Dubai', ' | KIF Realty'):
        if len(name) + len(suffix) <= TITLE_MAX:
            return name + suffix
    room = TITLE_MAX - len(' | KIF Realty') - 1
    return name[:room].rstrip(' .,-(') + '… | KIF Realty'


def _join_words(items, limit=None):
    """'a', 'a and b', 'a, b and c' (first `limit` items)."""
    items = [i for i in items if i][:limit] if limit else [i for i in items if i]
    if len(items) <= 1:
        return ''.join(items)
    return ', '.join(items[:-1]) + ' and ' + items[-1]


def _developer_summary(name):
    """Server-rendered facts for a developer page, from the cached catalog.

    Developer pages used to be filled in by JavaScript only, so crawlers saw
    the same ~136 words of template text on all ~1,200 of them (thin,
    duplicate content). This gives each page text of its own: the X-OPP
    overview, a summary of its listings, stats and the first page of cards.
    Cached data only - never calls the partner API inside the request.
    """
    from collections import Counter
    matched = filter_catalog(get_catalog(cached_only=True), {'developer_exact': name})
    record = next((d for d in xopp_get_developers(cached_only=True)
                   if (d.get('name') or '').strip().lower() == name.strip().lower()), {}) or {}

    districts = Counter(p['district'].strip() for p in matched if p['district'].strip())
    types = Counter(t.strip() for p in matched for t in p['property_type'].split(',') if t.strip())
    statuses = Counter(p['sales_status_name'].strip() for p in matched if p['sales_status_name'].strip())
    prices = [p['price_from'] for p in matched if p.get('price_from')]

    top_districts = [d for d, _ in districts.most_common(4)]
    top_types = [t for t, _ in types.most_common(4)]
    projects = [p['title'] for p in matched[:3] if p['title']]

    sentences = []
    if matched:
        n = len(matched)
        s = f"{name} currently has {n} project{'s' if n != 1 else ''} listed with KIF Realty"
        if top_districts:
            s += f" in {_join_words(top_districts)}" + (" and other Dubai communities" if len(districts) > 4 else "")
        sentences.append(s + '.')
        if projects:
            sentences.append(f"Featured projects include {_join_words(projects)}.")
        if top_types:
            sentences.append(f"Available property types include {_join_words([t.lower() for t in top_types])}.")
        if statuses:
            sentences.append("Listings range across " + _join_words([s.lower() for s, _ in statuses.most_common(3)])
                             + " stages, so ask an advisor which units are open right now.")
        if prices:
            sentences.append(f"Prices start from AED {min(prices):,.0f}, depending on the project and unit type.")
    else:
        sentences.append(f"{name} has no projects listed with KIF Realty at the moment. "
                         "Speak to an advisor about upcoming launches and resale options.")

    return {
        'overview': ' '.join((record.get('overview') or '').split()),
        'website': record.get('website') or '',
        'summary': ' '.join(sentences),
        'count': len(matched),
        'communities': len(districts),
        'types': len(types),
        # same format the page script uses for the stats bar
        'price_label': f"{min(prices) / 1e6:.1f}M" if prices else 'On Request',
        'cards': [to_card(p) for p in matched[:12]],
    }


def _render_developer_page(request, name, canonical_path):
    dev_content = get_developer_content(name)
    return render(request, 'developer_detail.html', {
        'facts': _developer_summary(name),
        'page_title': _developer_title(name),
        'MICROSERVICE_API': '/api',
        # developer_detail.html uses this in its title, description, canonical
        # and the script that loads the developer's listings.
        'developer_name': name,
        'canonical_path': canonical_path,
        # Hand-written landing sections (main/developer_content.py), if any
        'dev': dev_content,
        'faq_schema': faq_schema_json(dev_content) if dev_content else '',
    })


def developer_detail(request, slug):
    """One developer's page at its clean URL, /developers/<slug>/."""
    name = developer_index()[0].get(slug)
    if not name:
        raise Http404("Developer not found")
    return _render_developer_page(request, name, f'/developers/{slug}/')


def developers(request):
    # Old developer URLs were /developers/?name=<Name>. Send them (and any
    # bookmarks / indexed links) permanently to the clean /developers/<slug>/.
    if request.GET.get('name'):
        name = request.GET['name']
        path = developer_path(name)
        if path:
            return redirect(path, permanent=True)
        # Unknown name or developer list not cached yet: still show the page.
        return _render_developer_page(request, name, None)
    # Server-render the list so crawlers can read the developer names. The
    # page used to ship an empty grid that JavaScript filled in afterwards, so
    # Google indexed none of them. cached_only: never walk the partner API
    # inline - an empty list falls back to the old skeleton + JS behaviour.
    # Paginated (?page=N, plain links) so crawlers still reach every developer
    # without one ~1,200-card page.
    devs = sorted(_developers_with_counts() or [], key=lambda d: d['name'].strip().casefold())
    page_obj = Paginator(devs, DEVELOPERS_PER_PAGE).get_page(request.GET.get('page'))
    return render(request, 'developers.html', {
        'MICROSERVICE_API': '/api',
        'developers': page_obj.object_list,
        'page_obj': page_obj,
        'total_developers': len(devs),
        'page_range': page_obj.paginator.get_elided_page_range(page_obj.number, on_each_side=1, on_ends=1),
        'per_page': DEVELOPERS_PER_PAGE,
    })


@require_http_methods(["GET"])
def developers_from_properties(request):
    """Get developers - tries the X-OPP partner API first, then DB, then fallbacks"""
    resp = _xopp_developers_response()
    if resp:
        return resp

    from .models import Property

    # Try DB first
    qs = (Property.objects
          .exclude(developer='')
          .exclude(developer__isnull=True)
          .values_list('developer', flat=True)
          .distinct()
          .order_by('developer'))

    if qs.exists():
        data = [{'name': d} for d in qs]
        return JsonResponse({'status': True, 'data': data}, json_dumps_params={'ensure_ascii': False})

    # Hardcoded fallback — top UAE developers
    # (never call the retired microservice here: its 8s connect timeout would
    # stall this endpoint; the X-OPP background refresh heals the real list)
    fallback = [
        {'name': 'Emaar Properties'},
        {'name': 'DAMAC Properties'},
        {'name': 'Nakheel'},
        {'name': 'Meraas'},
        {'name': 'Dubai Properties'},
        {'name': 'Sobha Realty'},
        {'name': 'Aldar Properties'},
        {'name': 'Azizi Developments'},
        {'name': 'Binghatti Developers'},
        {'name': 'Omniyat'},
        {'name': 'Select Group'},
        {'name': 'Ellington Properties'},
        {'name': 'Tiger Properties'},
        {'name': 'Danube Properties'},
        {'name': 'Object 1'},
    ]
    return JsonResponse({'status': True, 'data': fallback}, json_dumps_params={'ensure_ascii': False})

# ---------------------------------------------------------------------------
# Public lead forms (popup + landing page enquiry modals)
# ---------------------------------------------------------------------------

WEB3FORMS_ENDPOINT = 'https://api.web3forms.com/submit'

# Never relay these to Web3Forms: internal plumbing, not lead data.
_LEAD_STRIP_FIELDS = {'csrfmiddlewaretoken', 'cf-turnstile-response', 'access_key'}


@require_http_methods(["POST"])
def lead_submit(request):
    """Verify Turnstile, store the lead, then try to deliver it.

    Delivery order matters. The lead is written to the database FIRST, so a
    verified enquiry is never lost no matter what any third party does next.

    Web3Forms is best-effort only: on their free plan they reject requests made
    from a server ("Use our API in client side ... Pro plan is required"), and
    our gunicorn box is exactly that. So a failure there must not fail the
    submission - the lead is already safe in the database and on its way to the
    CRM.
    """
    ok, error = turnstile_verify(request)
    if not ok:
        return JsonResponse({'success': False, 'message': error},
                            status=400, json_dumps_params={'ensure_ascii': False})

    data = request.POST
    full_name = (data.get('name') or '').strip()
    first_name, _, last_name = full_name.partition(' ')
    email = (data.get('email') or '').strip()
    phone = (data.get('phone') or '').strip()
    message = (data.get('message') or '').strip()

    if not (first_name and email and phone):
        return JsonResponse(
            {'success': False, 'message': 'Please fill in all required fields.'},
            status=400, json_dumps_params={'ensure_ascii': False})

    # Landing page modals ask for an area instead of a free-text message.
    area = (data.get('area_of_interest') or '').strip()
    source = (data.get('page_url') or '').strip()
    notes = "\n".join(filter(None, [
        message,
        f'Area of interest: {area}' if area else '',
        f'Submitted from: {source}' if source else '',
    ]))

    try:
        Contact.objects.create(
            first_name=first_name,
            last_name=last_name or '-',
            email=email,
            phone=phone,
            message=notes,
        )
    except Exception as e:
        # Losing the lead entirely is the one outcome worth shouting about.
        print(f"CRITICAL: could not store lead from {email}: {e}")

    try:
        send_lead_to_xopperp(first_name, last_name, email, phone, notes)
    except Exception as e:
        print(f"CRM webhook failed for lead {email}: {e}")

    # Best effort - see docstring. Never changes what the visitor sees.
    try:
        payload = {k: v for k, v in data.items() if k not in _LEAD_STRIP_FIELDS}
        payload['access_key'] = settings.WEB3FORMS_ACCESS_KEY
        payload.setdefault('subject', 'New website enquiry - KIF Realty')
        resp = requests.post(WEB3FORMS_ENDPOINT, json=payload,
                             headers={'Accept': 'application/json'}, timeout=10)
        if not resp.json().get('success'):
            print(f"Web3Forms did not accept the relay: {resp.text[:200]}")
    except Exception as e:
        print(f"Web3Forms relay unavailable: {e}")

    return JsonResponse(
        {'success': True,
         'message': 'Thank you! Our team will contact you shortly.'},
        json_dumps_params={'ensure_ascii': False})

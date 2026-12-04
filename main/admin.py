## 8. main/admin.py
from django.contrib import admin
from django.utils.html import format_html
from django.urls import reverse
from django.utils.safestring import mark_safe
from django.db.models import Count
from django import forms
from tinymce.widgets import TinyMCE
from .models import Contact, BlogPost, Category, Tag, Comment, Newsletter, JobVacancy, JobApplication

@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ['name', 'posts_count', 'created_at']
    search_fields = ['name', 'description']
    prepopulated_fields = {'slug': ('name',)}
    readonly_fields = ['created_at']
    
    def posts_count(self, obj):
        return obj.posts.filter(status='published').count()
    posts_count.short_description = 'Published Posts'


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):
    list_display = ['name', 'posts_count']
    search_fields = ['name']
    prepopulated_fields = {'slug': ('name',)}
    
    def posts_count(self, obj):
        return obj.posts.filter(status='published').count()
    posts_count.short_description = 'Posts Count'


class CommentInline(admin.TabularInline):
    model = Comment
    extra = 0
    readonly_fields = ['name', 'email', 'content', 'created_at']
    can_delete = True
    
    def has_add_permission(self, request, obj=None):
        return False

class BlogPostAdminForm(forms.ModelForm):
    content = forms.CharField(widget=TinyMCE(attrs={'cols': 80, 'rows': 30}))

    class Meta:
        model = BlogPost
        fields = '__all__'


class CommentAdminForm(forms.ModelForm):
    content = forms.CharField(widget=TinyMCE(attrs={'cols': 80, 'rows': 15}))

    class Meta:
        model = Comment
        fields = '__all__'

@admin.register(BlogPost)
class BlogPostAdmin(admin.ModelAdmin):
    form = BlogPostAdminForm
    list_display = [
        'title', 'category', 'written_by', 'status', 'is_featured', 
        'views', 'comments_count', 'published_at', 'thumbnail_preview'
    ]
    list_filter = [
        'status', 'category', 'is_featured', 'created_at', 
        'published_at', 'tags'
    ]
    search_fields = ['title', 'excerpt', 'content', 'meta_keywords', 'written_by', 'reviewed_by']
    prepopulated_fields = {'slug': ('title',)}
    readonly_fields = [
        'views', 'created_at', 'updated_at', 'thumbnail_preview',
        'written_by_photo_preview', 'reviewed_by_photo_preview'
    ]
    filter_horizontal = ['tags']
    date_hierarchy = 'published_at'
    
    fieldsets = [
        ('Content', {
            'fields': ['title', 'slug', 'excerpt', 'content', 'featured_image', 'thumbnail_preview']
        }),
        ('Classification', {
            'fields': ['category', 'tags', 'author', 'status', 'is_featured']
        }),
        ('Written / Reviewed By', {
            'fields': [
                'written_by', 'written_by_photo', 'written_by_photo_preview',
                'reviewed_by', 'reviewed_by_photo', 'reviewed_by_photo_preview',
            ],
            'description': 'Defaults to Fahadh Ismail and his photo. Change the name or upload a photo to override for this post.'
        }),
        ('Call To Action', {
            'fields': ['cta_heading', 'cta_subheading'],
            'description': 'Shown under the post. Leave the heading blank to hide it.'
        }),
        ('SEO', {
            'fields': ['seo_title', 'meta_description', 'meta_keywords'],
            'classes': ['collapse']
        }),
        ('Statistics', {
            'fields': ['views', 'created_at', 'updated_at', 'published_at'],
            'classes': ['collapse']
        }),
    ]

    inlines = [CommentInline]

    def _byline_photo_preview(self, url):
        return format_html(
            '<img src="{}" width="70" height="70" style="object-fit: cover; border-radius: 50%;" />',
            url
        )

    def written_by_photo_preview(self, obj):
        return self._byline_photo_preview(obj.written_by_photo_url)
    written_by_photo_preview.short_description = 'Current photo'

    def reviewed_by_photo_preview(self, obj):
        return self._byline_photo_preview(obj.reviewed_by_photo_url)
    reviewed_by_photo_preview.short_description = 'Current photo'
    
    actions = ['mark_published', 'mark_draft', 'mark_featured', 'unmark_featured']
    
    def thumbnail_preview(self, obj):
        if obj.featured_image:
            return format_html(
                '<img src="{}" width="100" height="60" style="object-fit: cover; border-radius: 5px;" />',
                obj.featured_image.url
            )
        return "No image"
    thumbnail_preview.short_description = 'Preview'
    
    def comments_count(self, obj):
        count = obj.comments.filter(is_approved=True).count()
        if count > 0:
            url = reverse('admin:main_comment_changelist', current_app=self.admin_site.name) + f'?post__id__exact={obj.id}'
            return format_html('<a href="{}">{} comments</a>', url, count)
        return '0 comments'
    comments_count.short_description = 'Comments'
    
    def mark_published(self, request, queryset):
        updated = queryset.update(status='published')
        # Set published_at for posts that don't have it
        for post in queryset.filter(published_at__isnull=True):
            from django.utils import timezone
            post.published_at = timezone.now()
            post.save(update_fields=['published_at'])
        self.message_user(request, f'{updated} posts marked as published.')
    mark_published.short_description = 'Mark selected posts as published'
    
    def mark_draft(self, request, queryset):
        updated = queryset.update(status='draft')
        self.message_user(request, f'{updated} posts marked as draft.')
    mark_draft.short_description = 'Mark selected posts as draft'
    
    def mark_featured(self, request, queryset):
        updated = queryset.update(is_featured=True)
        self.message_user(request, f'{updated} posts marked as featured.')
    mark_featured.short_description = 'Mark selected posts as featured'
    
    def unmark_featured(self, request, queryset):
        updated = queryset.update(is_featured=False)
        self.message_user(request, f'{updated} posts unmarked as featured.')
    unmark_featured.short_description = 'Remove featured status'
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related('category', 'author').prefetch_related('tags')
    
    def save_model(self, request, obj, form, change):
        if not obj.author_id:
            obj.author = request.user
        super().save_model(request, obj, form, change)


@admin.register(Comment)
class CommentAdmin(admin.ModelAdmin):
    list_display = ['name', 'post', 'is_approved', 'created_at', 'content_preview']
    list_filter = ['is_approved', 'created_at', 'post__category']
    search_fields = ['name', 'email', 'content', 'post__title']
    readonly_fields = ['created_at']
    actions = ['approve_comments', 'unapprove_comments']
    
    def content_preview(self, obj):
        return obj.content[:50] + '...' if len(obj.content) > 50 else obj.content
    content_preview.short_description = 'Content Preview'
    
    def approve_comments(self, request, queryset):
        updated = queryset.update(is_approved=True)
        self.message_user(request, f'{updated} comments approved.')
    approve_comments.short_description = 'Approve selected comments'
    
    def unapprove_comments(self, request, queryset):
        updated = queryset.update(is_approved=False)
        self.message_user(request, f'{updated} comments unapproved.')
    unapprove_comments.short_description = 'Unapprove selected comments'


@admin.register(Newsletter)
class NewsletterAdmin(admin.ModelAdmin):
    list_display = ['email', 'is_active', 'subscribed_at']
    list_filter = ['is_active', 'subscribed_at']
    search_fields = ['email']
    readonly_fields = ['subscribed_at']
    actions = ['activate_subscriptions', 'deactivate_subscriptions']
    
    def activate_subscriptions(self, request, queryset):
        updated = queryset.update(is_active=True)
        self.message_user(request, f'{updated} subscriptions activated.')
    activate_subscriptions.short_description = 'Activate selected subscriptions'
    
    def deactivate_subscriptions(self, request, queryset):
        updated = queryset.update(is_active=False)
        self.message_user(request, f'{updated} subscriptions deactivated.')
    deactivate_subscriptions.short_description = 'Deactivate selected subscriptions'


@admin.register(JobVacancy)
class JobVacancyAdmin(admin.ModelAdmin):
    list_display = [
        'title', 'department', 'location', 'job_type', 'is_active',
        'deadline', 'applications_link', 'created_at'
    ]
    list_filter = ['is_active', 'department', 'job_type', 'created_at']
    search_fields = ['title', 'description', 'location']
    prepopulated_fields = {'slug': ('title',)}
    readonly_fields = ['created_at', 'updated_at']
    list_editable = ['is_active']

    fieldsets = (
        ('Vacancy Details', {
            'fields': ('title', 'slug', 'department', 'location', 'job_type', 'experience', 'salary_range')
        }),
        ('Job Description', {
            'fields': ('description', 'responsibilities', 'requirements'),
            'description': 'Enter one responsibility/requirement per line.'
        }),
        ('Publishing', {
            'fields': ('is_active', 'deadline')
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )

    actions = ['activate_vacancies', 'deactivate_vacancies']

    # Only super admins can manage vacancies
    def has_add_permission(self, request):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser

    def applications_link(self, obj):
        count = obj.applications.count()
        if count > 0:
            url = reverse('admin:main_jobapplication_changelist') + f'?vacancy__id__exact={obj.id}'
            return format_html('<a href="{}">{} application(s)</a>', url, count)
        return '0 applications'
    applications_link.short_description = 'Applications'

    def activate_vacancies(self, request, queryset):
        updated = queryset.update(is_active=True)
        self.message_user(request, f'{updated} vacancy(ies) activated.')
    activate_vacancies.short_description = 'Activate selected vacancies'

    def deactivate_vacancies(self, request, queryset):
        updated = queryset.update(is_active=False)
        self.message_user(request, f'{updated} vacancy(ies) deactivated.')
    deactivate_vacancies.short_description = 'Deactivate selected vacancies'


@admin.register(JobApplication)
class JobApplicationAdmin(admin.ModelAdmin):
    list_display = ['name', 'vacancy', 'email', 'phone', 'cv_link', 'status', 'applied_at']
    list_filter = ['status', 'vacancy', 'applied_at']
    search_fields = ['name', 'email', 'phone', 'vacancy__title']
    readonly_fields = ['vacancy', 'name', 'email', 'phone', 'cv', 'cover_message', 'applied_at']
    list_editable = ['status']

    fieldsets = (
        ('Candidate', {
            'fields': ('vacancy', 'name', 'email', 'phone', 'cv', 'cover_message')
        }),
        ('Review', {
            'fields': ('status', 'applied_at')
        }),
    )

    actions = ['export_as_csv']

    def has_add_permission(self, request):
        return False

    def cv_link(self, obj):
        if obj.cv:
            return format_html('<a href="{}" target="_blank">Download CV</a>', obj.cv.url)
        return 'No CV'
    cv_link.short_description = 'CV'

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('vacancy')

    def export_as_csv(self, request, queryset):
        import csv
        from django.http import HttpResponse

        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="job_applications.csv"'

        writer = csv.writer(response)
        writer.writerow(['Name', 'Email', 'Phone', 'Vacancy', 'Status', 'CV', 'Applied At'])
        for app in queryset:
            writer.writerow([
                app.name,
                app.email,
                app.phone,
                app.vacancy.title,
                app.get_status_display(),
                app.cv.url if app.cv else 'No CV',
                app.applied_at.strftime('%Y-%m-%d %H:%M:%S'),
            ])
        return response
    export_as_csv.short_description = 'Export selected applications as CSV'


# Customize admin site header and title
admin.site.site_header = "KIF Realty Blog Administration"
admin.site.site_title = "KIF Realty Admin"
admin.site.index_title = "Welcome to KIF Realty Blog Admin"

# @admin.register(ContactMessage)
# class ContactMessageAdmin(admin.ModelAdmin):
#     list_display = ['name', 'email', 'subject', 'created_at', 'is_read']
#     list_filter = ['is_read', 'created_at']
#     search_fields = ['name', 'email', 'subject']
#     readonly_fields = ['created_at']
    
#     def mark_as_read(self, request, queryset):
#         queryset.update(is_read=True)
#     mark_as_read.short_description = "Mark selected messages as read"
    
#     actions = [mark_as_read]

# @admin.register(Newsletter)
# class NewsletterAdmin(admin.ModelAdmin):
#     list_display = ['email', 'subscribed_at', 'is_active']
#     list_filter = ['is_active', 'subscribed_at']
#     search_fields = ['email']
#     readonly_fields = ['subscribed_at']

# @admin.register(ContactInquiry)
# class ContactInquiryAdmin(admin.ModelAdmin):
#     list_display = ("first_name", "last_name", "email", "phone", "investment_budget", "submitted_at")
#     search_fields = ("first_name", "last_name", "email", "phone")
#     list_filter = ("investment_budget", "investment_type", "timeline", "preferred_location")

@admin.register(Contact)
class ContactAdmin(admin.ModelAdmin):
    list_display = [
        'full_name', 'email', 'phone', 'investment_budget', 
        'investment_type', 'timeline', 'is_contacted', 'created_at'
    ]
    list_filter = [
        'investment_budget', 'investment_type', 'preferred_location', 
        'timeline', 'is_contacted', 'created_at'
    ]
    search_fields = ['first_name', 'last_name', 'email', 'phone']
    readonly_fields = ['created_at', 'updated_at']
    list_editable = ['is_contacted']
    
    fieldsets = (
        ('Personal Information', {
            'fields': ('first_name', 'last_name', 'email', 'phone')
        }),
        ('Investment Details', {
            'fields': (
                'investment_budget', 'investment_type', 'preferred_location', 
                'timeline', 'property_interests'
            )
        }),
        ('Message', {
            'fields': ('message',)
        }),
        ('Status', {
            'fields': ('is_contacted',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    def full_name(self, obj):
        return obj.full_name
    full_name.short_description = 'Name'
    full_name.admin_order_field = 'first_name'
    
    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        return queryset.select_related()
    
    def changelist_view(self, request, extra_context=None):
        # Add summary statistics
        extra_context = extra_context or {}
        
        # Get statistics
        total_contacts = Contact.objects.count()
        contacted = Contact.objects.filter(is_contacted=True).count()
        pending = total_contacts - contacted
        
        # Recent contacts (last 7 days)
        from django.utils import timezone
        from datetime import timedelta
        recent_date = timezone.now() - timedelta(days=7)
        recent_contacts = Contact.objects.filter(created_at__gte=recent_date).count()
        
        extra_context['contact_stats'] = {
            'total': total_contacts,
            'contacted': contacted,
            'pending': pending,
            'recent': recent_contacts
        }
        
        return super().changelist_view(request, extra_context=extra_context)
    
    actions = ['mark_as_contacted', 'mark_as_not_contacted', 'export_as_csv']
    
    def mark_as_contacted(self, request, queryset):
        updated = queryset.update(is_contacted=True)
        self.message_user(request, f'{updated} contact(s) marked as contacted.')
    mark_as_contacted.short_description = 'Mark selected contacts as contacted'
    
    def mark_as_not_contacted(self, request, queryset):
        updated = queryset.update(is_contacted=False)
        self.message_user(request, f'{updated} contact(s) marked as not contacted.')
    mark_as_not_contacted.short_description = 'Mark selected contacts as not contacted'
    
    def export_as_csv(self, request, queryset):
        import csv
        from django.http import HttpResponse
        
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="contact_inquiries.csv"'
        
        writer = csv.writer(response)
        writer.writerow([
            'Name', 'Email', 'Phone', 'Investment Budget', 'Investment Type',
            'Property Interests', 'Preferred Location', 'Timeline', 'Message',
            'Contacted', 'Created At'
        ])
        
        for contact in queryset:
            writer.writerow([
                contact.full_name,
                contact.email,
                contact.phone,
                contact.get_investment_budget_display(),
                contact.get_investment_type_display(),
                contact.property_interests,
                contact.get_preferred_location_display(),
                contact.get_timeline_display(),
                contact.message,
                'Yes' if contact.is_contacted else 'No',
                contact.created_at.strftime('%Y-%m-%d %H:%M:%S')
            ])
        
        return response
    export_as_csv.short_description = 'Export selected contacts as CSV'

# ───────── Daily blog drafts written by Claude ─────────

import csv
import io
import time
from datetime import timedelta

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.http import require_POST

from . import blog_generator
from .blog_duplicates import find_similar
from .models import BlogAutomation, BlogDraft, BlogTopic

# Each article is a long API call; more than this in one click is better left to the daily run.
MAX_GENERATE_AT_ONCE = 10


def site_url(model_admin, name, *args):
    """An admin URL on the same site the page is shown on (/admin/ or the blog panel)."""
    return reverse(f'admin:{name}', args=args, current_app=model_admin.admin_site.name)


def generate_several(config, count, pause=65):
    """Write up to `count` waiting topics one after another, each into the next open day."""
    tried = set()
    for i in range(count):
        topic = blog_generator.waiting_topics().exclude(pk__in=tried).first()
        if not topic:
            break
        if i:
            time.sleep(pause)  # stay under the API's tokens-per-minute limit
        tried.add(topic.pk)
        try:
            blog_generator.generate_for_topic(topic, config, max_wait=20,
                                              day=blog_generator.next_open_day(config))
        except blog_generator.SetupError:
            raise  # e.g. missing API key: every other topic would fail the same way
        except blog_generator.GeneratorError:
            continue  # reason is saved on the topic; carry on with the next one


@admin.register(BlogDraft)
class BlogDraftAdmin(admin.ModelAdmin):
    """Drafts waiting for review. Editing opens the normal blog post form."""
    list_display = ('thumbnail', 'title', 'draft_for', 'created_at', 'preview', 'publish')
    list_display_links = ('title',)
    search_fields = ('title',)
    actions = ('publish_selected',)
    change_list_template = 'admin/main/blogdraft/change_list.html'

    def get_queryset(self, request):
        return super().get_queryset(request).filter(status='draft').select_related('category')

    def has_add_permission(self, request):
        return False  # drafts come from topics; write a post by hand under Blog posts

    def change_view(self, request, object_id, form_url='', extra_context=None):
        return redirect(site_url(self, 'main_blogpost_change', object_id))

    @admin.display(description='Image')
    def thumbnail(self, obj):
        if not obj.featured_image:
            return '-'
        return format_html('<img src="{}" alt="" style="width:96px;height:54px;object-fit:cover;'
                           'border-radius:4px">', obj.featured_image.url)

    @admin.display(description='Draft for')
    def draft_for(self, obj):
        topic = BlogTopic.objects.filter(post=obj).first()
        return topic.batch_date if topic and topic.batch_date else '-'

    @admin.display(description='Preview')
    def preview(self, obj):
        return format_html('<a class="button" href="{}" target="_blank">Preview</a>', obj.get_absolute_url())

    @admin.display(description='Publish')
    def publish(self, obj):
        # Submits the list's own form (which carries the CSRF token) to the publish URL.
        return format_html(
            '<button type="submit" class="button" formmethod="post" formaction="{}" '
            'onclick="return confirm(\'Publish this blog to the website?\')">Publish</button>',
            site_url(self, 'main_blogdraft_publish', obj.pk))

    @admin.action(description='Publish selected drafts', permissions=['change'])
    def publish_selected(self, request, queryset):
        count = 0
        for post in queryset:
            post.status = 'published'
            post.published_at = post.published_at or timezone.now()
            post.save(update_fields=['status', 'published_at'])
            count += 1
        self.message_user(request, f'{count} blog(s) published.')

    def get_urls(self):
        return [
            path('generate/', self.admin_site.admin_view(self.generate_view), name='main_blogdraft_generate'),
            path('<int:pk>/publish/', self.admin_site.admin_view(self.publish_view), name='main_blogdraft_publish'),
        ] + super().get_urls()

    def changelist_view(self, request, extra_context=None):
        extra_context = {**(extra_context or {}),
                         'default_generate_count': BlogAutomation.load().drafts_per_day or 1,
                         'max_generate_count': MAX_GENERATE_AT_ONCE}
        return super().changelist_view(request, extra_context)

    @method_decorator(require_POST)
    def publish_view(self, request, pk):
        if not self.has_change_permission(request):
            raise PermissionDenied
        post = get_object_or_404(BlogPost, pk=pk, status='draft')
        self.publish_selected(request, BlogPost.objects.filter(pk=post.pk))
        return redirect(site_url(self, 'main_blogdraft_changelist'))

    @method_decorator(require_POST)
    def generate_view(self, request):
        """Writes the next N topics in the queue, each into the next open daily slot."""
        if not self.has_change_permission(request):
            raise PermissionDenied
        config = BlogAutomation.load()
        try:
            asked = int(request.POST.get('count') or 1)
        except ValueError:
            asked = 1
        count = max(1, min(asked, MAX_GENERATE_AT_ONCE))
        blog_generator.release_stuck_topics()
        waiting = blog_generator.waiting_topics().count()
        if not waiting:
            self.message_user(request, 'No topics are waiting. Add some under Blog topics.', messages.WARNING)
            return redirect(site_url(self, 'main_blogdraft_changelist'))

        count = min(count, waiting)
        blog_generator.run_in_background(lambda: generate_several(config, count))
        self.message_user(request, f'Writing {count} blog(s) in the background. This takes about {2 * count} '
                                   'minute(s): refresh this page to see the drafts appear. If one fails, the '
                                   'reason is shown under Blog topics, in the "Last message" column.')
        if waiting < asked:
            self.message_user(request, f'Only {waiting} topic(s) were waiting. Add more under Blog topics.',
                              messages.WARNING)
        return redirect(site_url(self, 'main_blogdraft_changelist'))


class BulkTopicForm(forms.Form):
    topics = forms.CharField(
        required=False, widget=forms.Textarea(attrs={'rows': 14, 'cols': 100}),
        help_text='One topic per line. Optional points to cover go after a | sign.')
    file = forms.FileField(
        label='Or upload a file', required=False,
        widget=forms.ClearableFileInput(attrs={'accept': '.txt,.csv'}),
        help_text='A .txt file (one topic per line, same format as above) or a .csv file '
                  'with the topic in the first column and points to cover in the second.')
    start_date = forms.DateField(
        required=False, widget=forms.DateInput(attrs={'type': 'date'}),
        help_text='Optional. Spreads the topics over days from this date, using your drafts-per-day number.')

    @staticmethod
    def _check(topic, line):
        if not topic or len(topic) > 255:
            raise forms.ValidationError(f'Each line needs a topic of up to 255 characters: "{line[:60]}"')

    def _parse_lines(self, text):
        rows = []
        for line in text.splitlines():
            if not line.strip():
                continue
            topic, _, notes = line.partition('|')
            self._check(topic.strip(), line)
            rows.append((topic.strip(), notes.strip()))
        return rows

    def _parse_csv(self, text):
        rows = []
        for i, cells in enumerate(csv.reader(io.StringIO(text))):
            cells = [c.strip() for c in cells]
            if not cells or not any(cells):
                continue
            if i == 0 and cells[0].lower() in ('topic', 'topics', 'title'):
                continue  # header row
            self._check(cells[0], ', '.join(cells))
            rows.append((cells[0], cells[1] if len(cells) > 1 else ''))
        return rows

    def clean(self):
        data = super().clean()
        rows = self._parse_lines(data.get('topics') or '')
        upload = data.get('file')
        if upload:
            if upload.size > 2 * 1024 * 1024:
                raise forms.ValidationError('The file is too big. Keep it under 2 MB.')
            try:
                text = upload.read().decode('utf-8-sig')
            except UnicodeDecodeError:
                raise forms.ValidationError('Could not read the file. Save it as UTF-8 text or CSV.')
            name = upload.name.lower()
            if name.endswith('.csv'):
                rows += self._parse_csv(text)
            elif name.endswith('.txt'):
                rows += self._parse_lines(text)
            else:
                raise forms.ValidationError('Upload a .txt or .csv file.')
        if not rows:
            raise forms.ValidationError('Paste at least one topic or upload a file.')
        data['rows'] = rows
        return data


@admin.register(BlogTopic)
class BlogTopicAdmin(admin.ModelAdmin):
    list_display = ('topic', 'scheduled_for', 'status', 'batch_date', 'draft_link', 'note')
    list_filter = ('status', 'scheduled_for')
    search_fields = ('topic', 'notes')
    ordering = ('status', 'scheduled_for', 'pk')
    actions = ('retry',)
    readonly_fields = ('draft_link', 'note')
    change_list_template = 'admin/main/blogtopic/change_list.html'
    change_form_template = 'admin/main/blogtopic/change_form.html'

    @admin.display(description='Last message')
    def note(self, obj):
        return obj.last_error or '-'

    @admin.display(description='Blog')
    def draft_link(self, obj):
        if not obj.post:
            return '-'
        return format_html('<a href="{}">Open</a>', site_url(self, 'main_blogpost_change', obj.post.pk))

    @admin.action(description='Write selected topics again', permissions=['change'])
    def retry(self, request, queryset):
        count = queryset.exclude(status=BlogTopic.Status.GENERATING).update(
            status=BlogTopic.Status.PENDING, attempts=0, last_error='', batch_date=None)
        self.message_user(request, f'{count} topic(s) back in the queue.')

    def get_urls(self):
        return [path('bulk/', self.admin_site.admin_view(self.bulk_view), name='main_blogtopic_bulk')] + super().get_urls()

    def bulk_view(self, request):
        request.current_app = self.admin_site.name
        if not self.has_add_permission(request):
            raise PermissionDenied
        form = BulkTopicForm(request.POST, request.FILES) if request.method == 'POST' else BulkTopicForm()
        if request.method == 'POST' and form.is_valid():
            start = form.cleaned_data['start_date']
            config = BlogAutomation.load()
            per_day = max(1, config.drafts_per_day)
            rows, skipped = form.cleaned_data['rows'], []
            if config.skip_duplicates:
                seen = list(BlogTopic.objects.values_list('topic', flat=True))
                seen += list(BlogPost.objects.values_list('title', flat=True))
                unique = []
                for topic, notes in rows:
                    if find_similar(topic, seen):
                        skipped.append(topic)
                    else:
                        unique.append((topic, notes))
                        seen.append(topic)
                rows = unique
            BlogTopic.objects.bulk_create([
                BlogTopic(topic=topic, notes=notes,
                          scheduled_for=start + timedelta(days=i // per_day) if start else None)
                for i, (topic, notes) in enumerate(rows)
            ])
            self.message_user(request, f'{len(rows)} topic(s) added.')
            if skipped:
                self.message_user(request, f'{len(skipped)} duplicate(s) skipped: {"; ".join(skipped)}',
                                  messages.WARNING)
            return redirect(site_url(self, 'main_blogtopic_changelist'))
        context = {**self.admin_site.each_context(request), 'form': form,
                   'title': 'Add or upload topics', 'opts': self.opts}
        return render(request, 'admin/main/blogtopic/bulk_add.html', context)


@admin.register(BlogAutomation)
class BlogAutomationAdmin(admin.ModelAdmin):
    # The AI model name is technical; a wrong value would stop blog generation.
    exclude = ('model_name',)

    def has_add_permission(self, request):
        return not BlogAutomation.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        # Only one settings row: go straight to it.
        return redirect(site_url(self, 'main_blogautomation_change', BlogAutomation.load().pk))

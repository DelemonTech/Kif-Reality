## 4. main/models.py
from django.db import models
from django.core.validators import EmailValidator, RegexValidator
from django.utils import timezone
from django import forms
from django.db import models
from django.utils.text import slugify
from django.urls import reverse
from django.contrib.auth.models import User
from django.templatetags.static import static
from PIL import Image
import os

class Category(models.Model):
    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=100, unique=True, blank=True)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        verbose_name_plural = "Categories"
        ordering = ['name']
    
    def __str__(self):
        return self.name
    
    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)


class Tag(models.Model):
    name = models.CharField(max_length=50, unique=True)
    slug = models.SlugField(max_length=50, unique=True, blank=True)
    
    class Meta:
        ordering = ['name']
    
    def __str__(self):
        return self.name
    
    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)


# Default byline for blog posts; both are editable per post in the admin
DEFAULT_BLOG_BYLINE = 'Fahadh Ismail'
DEFAULT_BLOG_BYLINE_PHOTO = 'images/fahad-ismail.jpg'


class BlogPost(models.Model):
    STATUS_CHOICES = [
        ('draft', 'Draft'),
        ('published', 'Published'),
        ('archived', 'Archived'),
    ]
    
    title = models.CharField(max_length=200)
    slug = models.SlugField(max_length=200, unique=True, blank=True)
    excerpt = models.TextField(max_length=300, help_text="Brief description shown in blog list")
    content = models.TextField()
    featured_image = models.ImageField(upload_to='blog_images/', help_text="Main image for the blog post")
    category = models.ForeignKey(Category, on_delete=models.CASCADE, related_name='posts')
    tags = models.ManyToManyField(Tag, blank=True, related_name='posts')
    author = models.ForeignKey(User, on_delete=models.CASCADE, related_name='blog_posts')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft')
    is_featured = models.BooleanField(default=False, help_text="Show as featured post on blog page")
    seo_title = models.CharField(max_length=70, blank=True, help_text="SEO title for the browser tab / Google. Leave blank to use the post title")
    meta_description = models.CharField(max_length=160, blank=True, help_text="SEO meta description")
    meta_keywords = models.CharField(max_length=200, blank=True, help_text="SEO keywords (comma separated)")
    written_by = models.CharField(max_length=100, default=DEFAULT_BLOG_BYLINE, help_text="Name shown as 'Written By'")
    written_by_photo = models.ImageField(upload_to='blog_authors/', blank=True, help_text="Leave blank to use the default photo")
    reviewed_by = models.CharField(max_length=100, blank=True, default=DEFAULT_BLOG_BYLINE, help_text="Name shown as 'Reviewed By'. Leave blank to hide the section")
    reviewed_by_photo = models.ImageField(upload_to='blog_authors/', blank=True, help_text="Leave blank to use the default photo")
    cta_heading = models.CharField(max_length=200, blank=True, help_text="Heading of the call-to-action block under the post. Leave blank to hide the block")
    cta_subheading = models.TextField(blank=True, help_text="Text shown under the CTA heading")
    views = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    published_at = models.DateTimeField(null=True, blank=True)
    
    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['-published_at']),
            models.Index(fields=['status']),
            models.Index(fields=['is_featured']),
        ]
    
    def __str__(self):
        return self.title
    
    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.title)
        
        # Set published_at when status changes to published
        if self.status == 'published' and not self.published_at:
            from django.utils import timezone
            self.published_at = timezone.now()
            
        super().save(*args, **kwargs)
        
        # Resize featured image if it's too large
        if self.featured_image:
            img_path = self.featured_image.path
            if os.path.exists(img_path):
                with Image.open(img_path) as img:
                    if img.height > 600 or img.width > 1200:
                        img.thumbnail((1200, 600), Image.Resampling.LANCZOS)
                        img.save(img_path, optimize=True, quality=85)
    
    def get_absolute_url(self):
        return reverse('blog_detail', kwargs={'slug': self.slug})
    
    def increment_views(self):
        self.views += 1
        self.save(update_fields=['views'])
    
    @property
    def reading_time(self):
        """Calculate estimated reading time based on content length"""
        words = len(self.content.split())
        return max(1, round(words / 200))  # Average reading speed: 200 words per minute
    
    @property
    def comment_count(self):
        return self.comments.filter(is_approved=True).count()

    @property
    def written_by_photo_url(self):
        if self.written_by_photo:
            return self.written_by_photo.url
        return static(DEFAULT_BLOG_BYLINE_PHOTO)

    @property
    def reviewed_by_photo_url(self):
        if self.reviewed_by_photo:
            return self.reviewed_by_photo.url
        return static(DEFAULT_BLOG_BYLINE_PHOTO)


class Comment(models.Model):
    post = models.ForeignKey(BlogPost, on_delete=models.CASCADE, related_name='comments')
    name = models.CharField(max_length=100)
    email = models.EmailField()
    website = models.URLField(blank=True)
    content = models.TextField()
    is_approved = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        ordering = ['-created_at']
    
    def __str__(self):
        return f'Comment by {self.name} on {self.post.title}'


class Newsletter(models.Model):
    email = models.EmailField(unique=True)
    is_active = models.BooleanField(default=True)
    subscribed_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        ordering = ['-subscribed_at']
    
    def __str__(self):
        return self.email

class ContactMessage(models.Model):
    name = models.CharField(max_length=100)
    email = models.EmailField(validators=[EmailValidator()])
    phone = models.CharField(
        max_length=15, 
        validators=[RegexValidator(regex=r'^\+?1?\d{9,15}$')]
    )
    subject = models.CharField(max_length=200)
    message = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    is_read = models.BooleanField(default=False)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.name} - {self.subject}"

# class Newsletter(models.Model):
#     email = models.EmailField(unique=True, validators=[EmailValidator()])
#     subscribed_at = models.DateTimeField(auto_now_add=True)
#     is_active = models.BooleanField(default=True)

#     def __str__(self):
#         return self.email

class Contact(models.Model):
    # Personal Information
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    email = models.EmailField()
    phone = models.CharField(max_length=20)
    
    # Investment Details
    BUDGET_CHOICES = [
        ('500k-1m', '500K - 1M AED'),
        ('1m-2m', '1M - 2M AED'),
        ('2m-5m', '2M - 5M AED'),
        ('5m-10m', '5M - 10M AED'),
        ('10m+', '10M+ AED'),
    ]
    investment_budget = models.CharField(max_length=20, choices=BUDGET_CHOICES, blank=True)
    
    INVESTMENT_TYPE_CHOICES = [
        ('buy-to-live', 'Buy to Live'),
        ('buy-to-rent', 'Buy to Rent'),
        ('off-plan', 'Off-Plan Investment'),
        ('commercial', 'Commercial Property'),
        ('portfolio', 'Property Portfolio'),
    ]
    investment_type = models.CharField(max_length=20, choices=INVESTMENT_TYPE_CHOICES, blank=True)
    
    # Property Interests (stored as comma-separated values)
    property_interests = models.TextField(blank=True, help_text="Comma-separated property interests")
    
    LOCATION_CHOICES = [
        ('downtown-dubai', 'Downtown Dubai'),
        ('dubai-marina', 'Dubai Marina'),
        ('palm-jumeirah', 'Palm Jumeirah'),
        ('dubai-hills', 'Dubai Hills Estate'),
        ('business-bay', 'Business Bay'),
        ('jvc', 'Jumeirah Village Circle'),
        ('dubai-south', 'Dubai South'),
        ('palm-jebel-ali', 'Palm Jebel Ali'),
        ('other', 'Other / Multiple'),
    ]
    preferred_location = models.CharField(max_length=30, choices=LOCATION_CHOICES, blank=True)
    
    TIMELINE_CHOICES = [
        ('immediate', 'Immediate (This Month)'),
        ('3-months', 'Next 3 Months'),
        ('6-months', 'Next 6 Months'),
        ('1-year', 'Within 1 Year'),
        ('exploring', 'Just Exploring'),
    ]
    timeline = models.CharField(max_length=20, choices=TIMELINE_CHOICES, blank=True)
    
    # Additional Information
    message = models.TextField(blank=True, help_text="Additional requirements or questions")
    
    # System Fields
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    is_contacted = models.BooleanField(default=False, help_text="Mark as contacted")
    
    class Meta:
        db_table = 'contact_inquiries'
        verbose_name = 'Contact Inquiry'
        verbose_name_plural = 'Contact Inquiries'
        ordering = ['-created_at']
    
    def __str__(self):
        return f"{self.first_name} {self.last_name} - {self.email}"
    
    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}"
    
    @property
    def property_interests_list(self):
        """Return property interests as a list"""
        if self.property_interests:
            return [interest.strip() for interest in self.property_interests.split(',')]
        return []
    
    def set_property_interests(self, interests_list):
        """Set property interests from a list"""
        if interests_list:
            self.property_interests = ', '.join(interests_list)
        else:
            self.property_interests = ''

class ContactForm(forms.ModelForm):
    """Django ModelForm for Contact model (alternative to manual form handling)"""
    
    property_interests = forms.MultipleChoiceField(
        choices=[
            ('luxury-villa', 'Luxury Villas'),
            ('penthouse', 'Penthouses'),
            ('apartment', 'Apartments'),
            ('townhouse', 'Townhouses'),
            ('off-plan', 'Off-Plan Properties'),
            ('commercial', 'Commercial'),
        ],
        widget=forms.CheckboxSelectMultiple,
        required=False,
        label="Property Interests"
    )
    
    class Meta:
        model = Contact
        fields = [
            'first_name', 'last_name', 'email', 'phone',
            'investment_budget', 'investment_type', 'preferred_location',
            'timeline', 'property_interests', 'message'
        ]
        widgets = {
            'first_name': forms.TextInput(attrs={'class': 'form-control', 'required': True}),
            'last_name': forms.TextInput(attrs={'class': 'form-control', 'required': True}),
            'email': forms.EmailInput(attrs={'class': 'form-control', 'required': True}),
            'phone': forms.TextInput(attrs={'class': 'form-control', 'required': True}),
            'investment_budget': forms.Select(attrs={'class': 'form-control'}),
            'investment_type': forms.Select(attrs={'class': 'form-control'}),
            'preferred_location': forms.Select(attrs={'class': 'form-control'}),
            'timeline': forms.Select(attrs={'class': 'form-control'}),
            'message': forms.Textarea(attrs={
                'class': 'form-control', 
                'rows': 4,
                'placeholder': 'Tell us more about your specific requirements, preferred amenities, or any questions you have about Dubai real estate investment...'
            }),
        }
        
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Add empty option for select fields
        for field_name in ['investment_budget', 'investment_type', 'preferred_location', 'timeline']:
            self.fields[field_name].empty_label = f"Select {field_name.replace('_', ' ').title()}"
    
    def clean_property_interests(self):
        """Convert list of property interests to comma-separated string"""
        interests = self.cleaned_data.get('property_interests')
        if interests:
            return ', '.join(interests)
        return ''
    
    def save(self, commit=True):
        """Override save to handle property_interests field"""
        instance = super().save(commit=False)
        
        # Handle property interests
        interests = self.cleaned_data.get('property_interests')
        if interests:
            instance.property_interests = ', '.join(interests)
        
        if commit:
            instance.save()
        return instance

class ContactFormView(forms.Form):
    """Alternative form for contact page using regular Django Form"""
    
    first_name = forms.CharField(max_length=100, required=True)
    last_name = forms.CharField(max_length=100, required=True)
    email = forms.EmailField(required=True)
    phone = forms.CharField(max_length=20, required=True)
    
    investment_budget = forms.ChoiceField(
        choices=[('', 'Select Budget Range')] + Contact.BUDGET_CHOICES,
        required=False
    )
    
    investment_type = forms.ChoiceField(
        choices=[('', 'Select Investment Type')] + Contact.INVESTMENT_TYPE_CHOICES,
        required=False
    )
    
    property_interests = forms.MultipleChoiceField(
        choices=[
            ('luxury-villa', 'Luxury Villas'),
            ('penthouse', 'Penthouses'),
            ('apartment', 'Apartments'),
            ('townhouse', 'Townhouses'),
            ('off-plan', 'Off-Plan Properties'),
            ('commercial', 'Commercial'),
        ],
        widget=forms.CheckboxSelectMultiple,
        required=False
    )
    
    preferred_location = forms.ChoiceField(
        choices=[('', 'Select Preferred Location')] + Contact.LOCATION_CHOICES,
        required=False
    )
    
    timeline = forms.ChoiceField(
        choices=[('', 'Select Timeline')] + Contact.TIMELINE_CHOICES,
        required=False
    )
    
    message = forms.CharField(
        widget=forms.Textarea(attrs={
            'rows': 4,
            'placeholder': 'Tell us more about your specific requirements...'
        }),
        required=False
    )
    
    

    
    
    
# Add this to your main/models.py file


class Property(models.Model):
    """Store properties from external API for sitemap generation"""
    
    # API ID (unique identifier from external API)
    api_id = models.IntegerField(unique=True, db_index=True, help_text="Property ID from external API")
    
    # Basic Information (multilingual fields stored as JSON)
    title = models.CharField(max_length=500, help_text="Property title in English")
    slug = models.SlugField(max_length=550, unique=True, blank=True)
    description = models.TextField(blank=True)
    
    # Property Details
    property_type = models.CharField(
        max_length=50, 
        blank=True,
        choices=[
            ('residential', 'Residential'),
            ('commercial', 'Commercial'),
        ],
        help_text="Property type: residential (20) or commercial (3)"
    )
    unit_type = models.CharField(max_length=100, blank=True)
    
    # Location (stored as text, extracted from multilingual API response)
    city = models.CharField(max_length=100, blank=True, db_index=True)
    district = models.CharField(max_length=100, blank=True)
    
    # Pricing & Area
    low_price = models.DecimalField(
        max_digits=15, 
        decimal_places=2, 
        null=True, 
        blank=True,
        help_text="Minimum price in AED"
    )
    high_price = models.DecimalField(
        max_digits=15, 
        decimal_places=2, 
        null=True, 
        blank=True,
        help_text="Maximum price in AED"
    )
    min_area = models.DecimalField(
        max_digits=10, 
        decimal_places=2, 
        null=True, 
        blank=True,
        help_text="Minimum area in sq ft"
    )
    max_area = models.DecimalField(
        max_digits=10, 
        decimal_places=2, 
        null=True, 
        blank=True,
        help_text="Maximum area in sq ft"
    )
    
    # Property Features
    bedrooms = models.IntegerField(null=True, blank=True)
    bathrooms = models.IntegerField(null=True, blank=True)
    rooms = models.CharField(max_length=50, blank=True)
    
    # Images
    cover_image = models.URLField(max_length=500, blank=True, help_text="Cover image URL from API")
    
    # Status Fields
    property_status = models.CharField(
        max_length=50, 
        blank=True,
        help_text="e.g., Ready, Under Construction"
    )
    sales_status = models.CharField(
        max_length=50, 
        blank=True,
        help_text="Sales status from API"
    )
    delivery_year = models.IntegerField(null=True, blank=True)
    
    # Developer
    developer = models.CharField(max_length=200, blank=True, db_index=True)
    
    # Featured Status
    is_featured = models.BooleanField(default=False, db_index=True)
    
    # SEO
    meta_description = models.CharField(max_length=160, blank=True)
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    last_synced = models.DateTimeField(auto_now=True, help_text="Last time synced from API")
    
    # Visibility
    is_active = models.BooleanField(default=True, db_index=True)
    
    class Meta:
        db_table = 'properties'
        verbose_name = 'Property'
        verbose_name_plural = 'Properties'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['api_id']),
            models.Index(fields=['slug']),
            models.Index(fields=['is_active', '-created_at']),
            models.Index(fields=['property_type']),
            models.Index(fields=['city']),
            models.Index(fields=['is_featured']),
        ]
    
    def __str__(self):
        return f"{self.title} ({self.api_id})"
    
    def save(self, *args, **kwargs):
        # Auto-generate unique slug from title
        if not self.slug:
            base_slug = slugify(self.title)
            slug = base_slug
            counter = 1
            while Property.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug = f"{base_slug}-{counter}"
                counter += 1
            self.slug = slug
        
        # Auto-generate meta description if empty
        if not self.meta_description and self.title:
            desc = f"{self.title}"
            if self.city and self.district:
                desc += f" in {self.city}, {self.district}"
            elif self.city:
                desc += f" in {self.city}"
            if self.low_price:
                desc += f". Starting from {self.low_price:,.0f} AED"
            self.meta_description = desc[:160]
        
        super().save(*args, **kwargs)
    
    def get_absolute_url(self):
        """Return the URL for this property's detail page"""
        # This matches your property_detail URL pattern
        return reverse('property_detail', kwargs={'pk': self.api_id})
    
    @property
    def location(self):
        """Return formatted location string"""
        if self.city and self.district:
            return f"{self.city}, {self.district}"
        return self.city or self.district or "Dubai"
    
    @property
    def price_range(self):
        """Return formatted price range"""
        if self.low_price and self.high_price:
            return f"{self.low_price:,.0f} - {self.high_price:,.0f} AED"
        elif self.low_price:
            return f"From {self.low_price:,.0f} AED"
        return "Price on request"
    
    @property
    def area_range(self):
        """Return formatted area range"""
        if self.min_area and self.max_area:
            return f"{self.min_area:,.0f} - {self.max_area:,.0f} sq ft"
        elif self.min_area:
            return f"From {self.min_area:,.0f} sq ft"
        return "Area on request"
    
    @property
    def property_type_display(self):
        """Return readable property type"""
        return self.get_property_type_display() if self.property_type else "Property"


class ApiSnapshot(models.Model):
    """Durable copy of external API data (X-OPP catalog, developers list).

    Unlike the cache (which expires and can be lost on restarts), this survives
    everything: the site always has property data to serve, refreshed nightly
    by the `refresh_xopp` management command (cron) or the Celery task.
    """
    key = models.CharField(max_length=100, unique=True, db_index=True)
    data = models.JSONField()
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'API Snapshot'
        verbose_name_plural = 'API Snapshots'

    def __str__(self):
        return f"{self.key} (updated {self.updated_at:%Y-%m-%d %H:%M})"


class JobVacancy(models.Model):
    """Career openings posted by the super admin via Django admin"""

    JOB_TYPE_CHOICES = [
        ('full_time', 'Full Time'),
        ('part_time', 'Part Time'),
        ('contract', 'Contract'),
        ('internship', 'Internship'),
        ('remote', 'Remote'),
    ]

    DEPARTMENT_CHOICES = [
        ('sales', 'Sales'),
        ('marketing', 'Marketing'),
        ('operations', 'Operations'),
        ('finance', 'Finance'),
        ('hr', 'Human Resources'),
        ('it', 'IT & Technology'),
        ('admin', 'Administration'),
        ('other', 'Other'),
    ]

    title = models.CharField(max_length=200)
    slug = models.SlugField(max_length=220, unique=True, blank=True)
    department = models.CharField(max_length=30, choices=DEPARTMENT_CHOICES, default='sales')
    location = models.CharField(max_length=100, default='Dubai, UAE')
    job_type = models.CharField(max_length=20, choices=JOB_TYPE_CHOICES, default='full_time')
    experience = models.CharField(max_length=100, blank=True, help_text="e.g. 2-4 years")
    salary_range = models.CharField(max_length=100, blank=True, help_text="e.g. AED 8,000 - 12,000 (optional, leave blank to hide)")
    description = models.TextField(help_text="Overview of the role")
    responsibilities = models.TextField(blank=True, help_text="One responsibility per line")
    requirements = models.TextField(blank=True, help_text="One requirement per line")
    is_active = models.BooleanField(default=True, help_text="Only active vacancies are shown on the careers page")
    deadline = models.DateField(null=True, blank=True, help_text="Optional application deadline")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Job Vacancy'
        verbose_name_plural = 'Job Vacancies'
        ordering = ['-created_at']

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        if not self.slug:
            base_slug = slugify(self.title)
            slug = base_slug
            counter = 1
            while JobVacancy.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug = f"{base_slug}-{counter}"
                counter += 1
            self.slug = slug
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse('career_detail', kwargs={'slug': self.slug})

    @property
    def is_open(self):
        if not self.is_active:
            return False
        if self.deadline and self.deadline < timezone.localdate():
            return False
        return True

    @property
    def responsibilities_list(self):
        return [line.strip() for line in self.responsibilities.splitlines() if line.strip()]

    @property
    def requirements_list(self):
        return [line.strip() for line in self.requirements.splitlines() if line.strip()]

    @property
    def applications_count(self):
        return self.applications.count()


class JobApplication(models.Model):
    """Candidate applications submitted from the careers page"""

    STATUS_CHOICES = [
        ('new', 'New'),
        ('reviewed', 'Reviewed'),
        ('shortlisted', 'Shortlisted'),
        ('interviewed', 'Interviewed'),
        ('hired', 'Hired'),
        ('rejected', 'Rejected'),
    ]

    vacancy = models.ForeignKey(JobVacancy, on_delete=models.CASCADE, related_name='applications')
    name = models.CharField(max_length=100)
    email = models.EmailField(validators=[EmailValidator()])
    phone = models.CharField(
        max_length=20,
        validators=[RegexValidator(regex=r'^\+?[\d\s\-]{7,20}$', message='Enter a valid phone number.')]
    )
    cv = models.FileField(upload_to='career_cvs/%Y/%m/', blank=True, null=True, help_text="Optional CV (PDF/DOC/DOCX)")
    cover_message = models.TextField(blank=True, help_text="Optional message from the candidate")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='new')
    applied_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Job Application'
        verbose_name_plural = 'Job Applications'
        ordering = ['-applied_at']

    def __str__(self):
        return f"{self.name} - {self.vacancy.title}"

# ───────── Daily blog drafts written by Claude (see main/blog_generator.py) ─────────

class BlogDraft(BlogPost):
    """Same table as BlogPost; gives drafts their own entry in the admin menu."""

    class Meta:
        proxy = True
        verbose_name = 'Blog draft'
        verbose_name_plural = 'Blog drafts'


class BlogTopic(models.Model):
    """One article you want written. The daily job turns these into blog drafts."""

    class Status(models.TextChoices):
        PENDING = 'pending', 'Waiting'
        GENERATING = 'generating', 'Being written'
        DONE = 'done', 'Draft created'
        FAILED = 'failed', 'Failed'
        DUPLICATE = 'duplicate', 'Skipped (duplicate)'

    topic = models.CharField(max_length=255)
    notes = models.TextField(blank=True, help_text="Points to cover, facts and sources you want used.")
    scheduled_for = models.DateField(
        null=True, blank=True, help_text="Earliest date to write it. Leave blank for the next free slot.")
    image = models.ImageField(
        upload_to='blog_images/', null=True, blank=True,
        help_text="Optional. If empty, a matching stock photo (or a title cover) is added automatically.")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True)
    post = models.ForeignKey(BlogPost, null=True, blank=True, on_delete=models.SET_NULL, editable=False)
    allow_duplicate = models.BooleanField(
        "Write even if similar", default=False,
        help_text="Tick only if you really want another article on a subject you already have.")
    batch_date = models.DateField("Draft for", null=True, blank=True, editable=False, db_index=True)
    image_query = models.CharField(max_length=200, blank=True, editable=False)
    attempts = models.PositiveSmallIntegerField(default=0, editable=False)
    last_error = models.TextField(blank=True, editable=False)
    generated_at = models.DateTimeField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.topic

    def existing_match(self):
        """An existing topic or blog title that this topic repeats, or None."""
        from main.blog_duplicates import find_similar
        topics = BlogTopic.objects.exclude(pk=self.pk).exclude(status=self.Status.DUPLICATE)
        posts = BlogPost.objects.exclude(pk=self.post_id)
        # When writing, only topics already written count; waiting ones are not articles yet.
        if self.pk:
            topics = topics.filter(status=self.Status.DONE)
        return (find_similar(self.topic, topics.values_list('topic', flat=True))
                or find_similar(self.topic, posts.values_list('title', flat=True)))

    def clean(self):
        from django.core.exceptions import ValidationError
        if self.pk or self.allow_duplicate or not BlogAutomation.load().skip_duplicates:
            return
        match = self.existing_match()
        if match:
            raise ValidationError({'topic': f'This repeats "{match}". Change it, or tick "Write even if similar".'})


class BlogAutomation(models.Model):
    """Settings for automatic drafts. There is only ever one row."""

    enabled = models.BooleanField("Create drafts automatically", default=True,
                                  help_text="Untick to pause the daily 9:00 AM run.")
    drafts_per_day = models.PositiveSmallIntegerField(default=3)
    skip_duplicates = models.BooleanField(
        "Avoid duplicates", default=True,
        help_text="Skip topics and articles that repeat ones you already have.")
    word_count = models.PositiveSmallIntegerField("Words per article", default=1200)
    model_name = models.CharField("Claude model", max_length=100, default='claude-opus-5-5')
    category = models.ForeignKey(
        Category, null=True, blank=True, on_delete=models.SET_NULL,
        help_text="Category for new drafts. If empty, 'Dubai Real Estate' is used (created if needed).")
    author = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
        help_text="Admin user saved as the post's author. If empty, the first superuser is used.")
    written_by = models.CharField(max_length=100, default=DEFAULT_BLOG_BYLINE, blank=True,
                                  help_text="Name shown as 'Written By' on new drafts.")
    cta_heading = models.CharField(max_length=200, blank=True,
                                   default='Ready to Invest in Dubai Real Estate?',
                                   help_text="Call-to-action heading under each new draft. Leave blank to hide.")
    cta_subheading = models.TextField(blank=True,
                                      default='Talk to a KIF Realty property expert for free, honest advice.')

    class Meta:
        verbose_name = 'Blog automation settings'
        verbose_name_plural = 'Blog automation settings'

    def __str__(self):
        return 'Blog automation settings'

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        return cls.objects.get_or_create(pk=1)[0]

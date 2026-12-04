import json
import tempfile
from datetime import timedelta
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

import anthropic
import httpx2
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image

from main import blog_generator as g
from main.blog_duplicates import find_similar
from main.models import BlogAutomation, BlogPost, BlogTopic, Category


class BlogAutomationTests(TestCase):
    def setUp(self):
        override = override_settings(MEDIA_ROOT=tempfile.mkdtemp(), ANTHROPIC_API_KEY='test-key', PIXABAY_API_KEY='')
        override.enable()
        self.addCleanup(override.disable)
        # No test may reach the real photo services.
        offline = patch('main.blog_generator.http.get', return_value=Mock(status_code=503))
        offline.start()
        self.addCleanup(offline.stop)
        # The admin button writes in a background thread; run it inline here.
        inline = patch('main.blog_generator.run_in_background', side_effect=lambda job: job())
        inline.start()
        self.addCleanup(inline.stop)
        self.boss = User.objects.create_superuser('boss', 'boss@example.com', 'pw')

    def _reply(self, status=200):
        """A fake Claude reply, or the error the SDK would raise for that status."""
        if status != 200:
            response = httpx2.Response(status, request=httpx2.Request('POST', 'https://api.anthropic.com/v1/messages'))
            raise anthropic.AuthenticationError('bad key', response=response, body=None)
        article = {'title': f'Buying in Dubai {uuid4().hex} {uuid4().hex}', 'seo_title': 'Buying property in Dubai',
                   'seo_description': 'A practical guide for first-time buyers.',
                   'keywords': 'dubai property, buy apartment dubai',
                   'image_query': 'dubai skyline; apartment interior; handshake',
                   'content_html': '<h1>Intro</h1><p onclick="x()">' + 'Useful text. ' * 80 +
                                   '</p><script>bad()</script><a href="https://evil.example">out</a>'
                                   '<a href="/contact/">contact us</a>'}
        return SimpleNamespace(stop_reason='end_turn', content=[SimpleNamespace(type='text', text=json.dumps(article))])

    def _claude(self, status=200):
        return patch('main.blog_generator._send_to_claude', side_effect=lambda **k: self._reply(status))

    def test_daily_run_creates_three_complete_drafts_once(self):
        for i in range(5):
            BlogTopic.objects.create(topic=f'Separate subject {i}')
        with self._claude():
            self.assertEqual(len(g.generate_daily_drafts(pause=0, log=lambda m: None)), 3)
            self.assertEqual(g.generate_daily_drafts(pause=0, log=lambda m: None), [])
        self.assertEqual(BlogPost.objects.filter(status='draft').count(), 3)
        post = BlogPost.objects.first()
        for name in ('title', 'slug', 'excerpt', 'content', 'featured_image', 'category', 'author',
                     'seo_title', 'meta_description', 'meta_keywords'):
            self.assertTrue(getattr(post, name), name)
        self.assertEqual(post.category.name, 'Dubai Real Estate')
        self.assertEqual(post.author, self.boss)
        for bad in ('script', 'onclick', 'evil', '<h1'):
            self.assertNotIn(bad, post.content)
        self.assertIn('<a href="/contact/">contact us</a>', post.content)

    def test_bad_key_leaves_topic_waiting(self):
        topic = BlogTopic.objects.create(topic='Waiting topic')
        with self._claude(401), self.assertRaises(g.SetupError):
            g.generate_daily_drafts(pause=0, log=lambda m: None)
        topic.refresh_from_db()
        self.assertEqual((topic.status, topic.attempts), (BlogTopic.Status.PENDING, 0))
        self.assertIn('401', topic.last_error)
        self.assertEqual(BlogPost.objects.count(), 0)

    def test_switched_off_creates_nothing(self):
        BlogTopic.objects.create(topic='Some topic')
        config = BlogAutomation.load()
        config.enabled = False
        config.save()
        with self._claude() as claude:
            self.assertEqual(g.generate_daily_drafts(pause=0, log=lambda m: None), [])
        self.assertFalse(claude.called)

    def test_admin_bulk_add_generate_preview_and_publish(self):
        self.client.force_login(self.boss)
        self.client.post('/admin/main/blogtopic/bulk/', {'topics': 'One | a\nTwo\nThree\nFour', 'start_date': '2020-01-01'})
        self.assertEqual(BlogTopic.objects.count(), 4)
        self.assertEqual(str(BlogTopic.objects.get(topic='Four').scheduled_for), '2020-01-02')
        with self._claude():
            self.client.post('/admin/main/blogdraft/generate/', {'count': '1'})
        post = BlogPost.objects.get()
        page = self.client.get('/admin/main/blogdraft/')
        self.assertContains(page, f'/admin/main/blogdraft/{post.pk}/publish/')
        self.assertContains(page, 'name="count"')
        # Visitors can't see a draft; staff can preview it.
        self.client.logout()
        self.assertEqual(self.client.get(post.get_absolute_url()).status_code, 404)
        self.client.force_login(self.boss)
        self.assertEqual(self.client.get(post.get_absolute_url()).status_code, 200)
        self.assertEqual(self.client.get(f'/admin/main/blogdraft/{post.pk}/publish/').status_code, 405)
        self.client.post(f'/admin/main/blogdraft/{post.pk}/publish/')
        post.refresh_from_db()
        self.assertEqual(post.status, 'published')
        self.assertIsNotNone(post.published_at)
        for url in ('/admin/main/blogtopic/', '/admin/main/blogtopic/add/', '/admin/main/blogtopic/bulk/'):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.assertEqual(self.client.get('/admin/main/blogautomation/', follow=True).status_code, 200)

    def test_generate_several_at_once_fills_days_in_order(self):
        today = g.local_today()
        for i in range(5):
            BlogTopic.objects.create(topic=f'Separate subject {i}', scheduled_for=today)
        self.client.force_login(self.boss)
        self.assertContains(self.client.get('/admin/main/blogdraft/'), 'value="3"')  # drafts per day
        with self._claude(), patch('main.admin.time.sleep') as sleep:
            self.client.post('/admin/main/blogdraft/generate/', {'count': '4'})
        self.assertEqual(BlogTopic.objects.filter(status=BlogTopic.Status.DONE).count(), 4)
        self.assertEqual(sleep.call_count, 3)  # paused between articles, not before the first
        self.assertEqual(g.made_for(today), 3)
        self.assertEqual(g.made_for(today + timedelta(days=1)), 1)

    def test_topics_can_be_uploaded_as_txt_or_csv(self):
        self.client.force_login(self.boss)
        self.assertContains(self.client.get('/admin/main/blogtopic/add/'), 'upload a .txt / .csv file')
        txt = SimpleUploadedFile('topics.txt', b'Golden visa through property | rules\n\nJVC rental guide\n')
        self.client.post('/admin/main/blogtopic/bulk/', {'file': txt})
        csv_file = SimpleUploadedFile('topics.csv', b'topic,notes\nOff-plan payment plans,"stages, risks"\n')
        self.client.post('/admin/main/blogtopic/bulk/', {'file': csv_file})
        self.assertEqual(dict(BlogTopic.objects.values_list('topic', 'notes')), {
            'Golden visa through property': 'rules',
            'JVC rental guide': '',
            'Off-plan payment plans': 'stages, risks',
        })
        bad = SimpleUploadedFile('topics.pdf', b'x')
        self.assertContains(self.client.post('/admin/main/blogtopic/bulk/', {'file': bad}), 'Upload a .txt or .csv file')
        self.assertContains(self.client.post('/admin/main/blogtopic/bulk/', {}), 'Paste at least one topic')

    def test_matching_photo_is_used_when_found(self):
        jpeg = BytesIO()
        Image.new('RGB', (40, 20)).save(jpeg, 'JPEG')

        def fake_get(url, **kwargs):
            if url != 'https://pixabay.com/api/':
                return Mock(status_code=200, content=jpeg.getvalue())
            hits = [{'id': i, 'user': 'A <b>', 'pageURL': f'https://pixabay.com/photos/{i}/', 'tags': 'city, skyline',
                     'largeImageURL': f'https://pixabay.com/get/{i}.jpg'} for i in (11, 22)]
            return Mock(status_code=200, json=Mock(return_value={'hits': hits}))

        for i in range(2):
            BlogTopic.objects.create(topic=f'Separate subject {i}')
        with override_settings(PIXABAY_API_KEY='k'), patch('main.blog_generator.http.get', fake_get), self._claude():
            first, second = g.generate_daily_drafts(pause=0, log=lambda m: None)
        self.assertIn('photo-', first.featured_image.name)
        self.assertNotEqual(first.featured_image.name.split('-')[1], second.featured_image.name.split('-')[1])
        self.assertEqual(first.content.count('Image by'), 1)
        self.assertNotIn('<b>', first.content)

    def test_title_cover_when_no_photo(self):
        BlogTopic.objects.create(topic='Separate subject')
        with self._claude():
            post, = g.generate_daily_drafts(pause=0, log=lambda m: None)
        self.assertTrue(post.featured_image.name.endswith(f'{post.slug}.jpg'))
        self.assertIn('title cover', BlogTopic.objects.get().last_error)

    def test_duplicates_are_skipped(self):
        self.assertIsNone(find_similar('Off-plan payment plans', ['Ready property payment plans']))
        category = Category.objects.create(name='News')
        BlogPost.objects.create(title='Golden Visa Through Property', slug='x', excerpt='x', content='<p>x</p>',
                                featured_image='blog_images/x.jpg', category=category, author=self.boss)
        self.client.force_login(self.boss)
        self.client.post('/admin/main/blogtopic/bulk/', {
            'topics': 'Golden visa through property in Dubai\nJVC rental guide\nJVC rental guides\nMarina view flats'})
        self.assertEqual(sorted(BlogTopic.objects.values_list('topic', flat=True)), ['JVC rental guide', 'Marina view flats'])

"""Opt-in decoration of the existing pricing/account page; no parallel portal."""
def decorate_site(filename,document):
    if filename=='upgrade.html':
        return document.replace('</body>','<script defer src="/static/new_subscription_checkout.js"></script></body>')
    return document

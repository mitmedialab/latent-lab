"""Email helpers.

Import the concrete module you need rather than this package root:

- ``shared.email_tasks.sender`` — provider-agnostic transactional email
  (SendGrid HTTP API → SMTP → not-configured). Safe to import anywhere;
  needs only ``requests`` + stdlib.
- ``shared.email_tasks.main`` — legacy SendGrid dynamic-template emails
  used by the processing pipeline. Requires the ``sendgrid`` package,
  which only the processing server installs.

The package root deliberately re-exports nothing so that importing
``sender`` on the app server never drags in the ``sendgrid`` dependency.
"""

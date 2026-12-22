from getpass import getpass
from django.contrib.auth.models import User, Group
from django.contrib.auth.password_validation import validate_password
from django.core.management.base import BaseCommand, CommandError
from django.core.exceptions import ValidationError
from django.db import transaction

class Command(BaseCommand):
    help='Create an employee account interactively; password is not stored in shell history.'
    def add_arguments(self,parser):
        parser.add_argument('username')
        parser.add_argument('role',choices=['dispatcher','mechanic','privacy','admin'])
    @transaction.atomic
    def handle(self,*args,**options):
        if User.objects.filter(username=options['username']).exists(): raise CommandError('User already exists.')
        user=User(username=options['username'])
        password=getpass('Password: ')
        if password!=getpass('Repeat password: '): raise CommandError('Passwords differ.')
        try: validate_password(password,user)
        except ValidationError as exc: raise CommandError('; '.join(exc.messages))
        user.set_password(password)
        user.is_superuser=options['role']=='admin'
        user.is_staff=user.is_superuser
        user.full_clean()
        user.save()
        if not user.is_superuser:
            group,_=Group.objects.get_or_create(name=options['role'])
            user.groups.add(group)
        self.stdout.write('Account created.')

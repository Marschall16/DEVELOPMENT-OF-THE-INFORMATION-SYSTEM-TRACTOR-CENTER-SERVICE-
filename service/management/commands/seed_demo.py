import secrets
from datetime import timedelta
from django.conf import settings
from django.contrib.auth.models import User, Group
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from service.models import Customer, Equipment, Ticket, Line, History

class Command(BaseCommand):
    help='Create synthetic demonstration data. Never overwrites existing users.'
    @transaction.atomic
    def handle(self,*args,**options):
        if settings.PRODUCTION: raise CommandError('Demo seed is disabled in production.')
        if User.objects.exists():
            self.stdout.write('Existing users found; no changes made.')
            return
        users={}
        access=['Учебный стенд: только вымышленные данные. Пароли созданы случайно.','http://127.0.0.1:8765/','']
        for name in ['dispatcher','mechanic','mechanic2','privacy','admin']:
            password=secrets.token_urlsafe(18)
            user=User.objects.create_user(username=name,password=password,is_superuser=name=='admin',is_staff=name=='admin')
            if name!='admin':
                group,_=Group.objects.get_or_create(name='mechanic' if name.startswith('mechanic') else name)
                user.groups.add(group)
            users[name]=user
            access.append(f'{name}: {password}')
        today=timezone.localdate()
        names=['Хозяйство «Северное поле»','Агропарк «Луговой»','Кооператив «Рассвет»']
        equipment=[]
        for i,name in enumerate(names):
            c=Customer.objects.create(name=name,contact=f'Представитель хозяйства {i+1}',email='',basis='consent',evidence=f'СГ-{i+1}',consent_date=today,retention_until=today+timedelta(days=90))
            equipment.append(Equipment.objects.create(customer=c,model=['МТЗ 82.1','John Deere 6155M','Кировец К-744Р'][i],serial=f'ТС-00{i+1}',hours=[2450,1280,3800][i]))
        samples=[('Падение давления в гидросистеме','repair','urgent',-1),('Плановое техническое обслуживание','new','normal',2),('Проверка топливной аппаратуры','diagnosis','high',0),('Замена сцепления','approval','normal',1),('Диагностика электрооборудования','new','normal',4),('Замена фильтров и масла','done','normal',-2)]
        for i,(title,status,priority,days) in enumerate(samples):
            t=Ticket.objects.create(equipment=equipment[i%3],title=title,description='Проверить узел по регламенту обслуживания.',priority=priority,status=status,mechanic=users['mechanic' if i%2==0 else 'mechanic2'],due=today+timedelta(days=days),onsite=i%2==0,approved=status in ['repair','done'],approval_ref='Согласование состава работ' if status in ['repair','done'] else '',resolution='Ремонт завершён, контрольная проверка выполнена.' if status=='done' else '')
            Line.objects.create(ticket=t,kind='work',name='Диагностика и проверка узла',quantity=2,price=1800)
            if status in ['repair','done','approval']: Line.objects.create(ticket=t,kind='part',name='Ремонтный комплект',quantity=1,price=4200)
            History.objects.create(ticket=t,actor=users['dispatcher'],event='Заявка зарегистрирована')
        (settings.BASE_DIR/'demo-access.txt').write_text('\n'.join(access),encoding='utf-8')
        self.stdout.write('Synthetic data created. Credentials saved to ignored demo-access.txt.')

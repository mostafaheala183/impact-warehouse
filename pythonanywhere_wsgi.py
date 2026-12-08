# +--------------------------------------------------------------------------+
# |  ملف إعداد WSGI الخاص بـ PythonAnywhere                                   |
# |  حساب: impactwms365                                                      |
# +--------------------------------------------------------------------------+

import sys
import os

username = 'impactwms365'

# مسار مجلد المشروع على السيرفر
project_home = f'/home/{username}/impact_sestym'
if project_home not in sys.path:
    sys.path.insert(0, project_home)

# تحميل المتغيرات السرية من ملف .env (خارج Git)
env_path = os.path.join(project_home, '.env')
if os.path.exists(env_path):
    with open(env_path, encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                k, v = line.split('=', 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

# ملاحظة: يجب تعيين SECRET_KEY في ملف .env أو متغيرات البيئة على السيرفر
# استيراد تطبيق Flask
from app import app as application

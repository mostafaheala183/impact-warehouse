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

# تفعيل البيئة وتعيين مفتاح الأمان
os.environ['SECRET_KEY'] = 'IMPACT_WMS_CLOUD_PRODUCTION_KEY_2026'

# استيراد تطبيق Flask
from app import app as application

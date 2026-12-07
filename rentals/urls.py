from django.urls import path

from . import views

urlpatterns = [
    path('', views.dashboard, name='dashboard'),
    path('signup/', views.signup, name='signup'),
    path('payments/<int:pk>/pay/', views.take_payment, name='take_payment'),
    path('payments/<int:pk>/receipt/', views.receipt, name='receipt'),
    path('properties/add/', views.property_add, name='property_add'),
    path('tenants/', views.tenant_list, name='tenant_list'),
    path('tenants/add/', views.tenant_add, name='tenant_add'),
    path('tenants/<int:pk>/', views.tenant_detail, name='tenant_detail'),
    path('tenants/<int:pk>/edit/', views.tenant_edit, name='tenant_edit'),
    path('tenants/<int:pk>/vacate/', views.tenant_vacate, name='tenant_vacate'),
    path('tenants/<int:pk>/aadhaar/', views.tenant_aadhaar, name='tenant_aadhaar'),
    path('tenants/<int:pk>/delete/', views.tenant_delete, name='tenant_delete'),
]

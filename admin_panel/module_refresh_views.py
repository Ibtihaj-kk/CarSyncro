from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from .decorators import admin_required
from .models import ActivityLogType, ModuleRefreshOperation
from .module_refresh_service import get_available_modules, rollback_module_refresh, run_module_refresh
from .session_manager import require_valid_admin_session
from .utils import log_activity


@login_required
@admin_required(min_role='admin')
@require_valid_admin_session
@require_http_methods(['GET', 'POST'])
def module_refresh_console_view(request):
    if request.method == 'POST':
        intent = request.POST.get('intent', '').strip()
        if intent == 'refresh':
            module = request.POST.get('module', '').strip()
            dry_run = request.POST.get('dry_run') == 'on'
            protect_privileged = request.POST.get('protect_privileged_accounts') == 'on'
            try:
                operation = run_module_refresh(
                    module=module,
                    user=request.user,
                    dry_run=dry_run,
                    protect_privileged_accounts=protect_privileged,
                )
                action_label = 'dry run' if dry_run else 'refresh'
                messages.success(request, f'{module.title()} module {action_label} completed.')
                log_activity(
                    request.user,
                    ActivityLogType.UPDATE,
                    f'Executed {module} module {action_label}',
                    request=request,
                    data={
                        'module': module,
                        'dry_run': dry_run,
                        'operation_id': operation.id,
                    },
                )
            except Exception as exc:
                messages.error(request, f'Failed to refresh module: {str(exc)}')
        elif intent == 'rollback':
            operation_id = request.POST.get('operation_id')
            try:
                refresh_operation = ModuleRefreshOperation.objects.get(
                    id=operation_id,
                    action=ModuleRefreshOperation.Action.REFRESH,
                )
                rollback_operation = rollback_module_refresh(refresh_operation, request.user)
                messages.success(
                    request,
                    f'Rollback completed for {refresh_operation.module.title()} module (operation #{rollback_operation.id}).',
                )
                log_activity(
                    request.user,
                    ActivityLogType.UPDATE,
                    f'Rolled back {refresh_operation.module} module refresh',
                    request=request,
                    data={
                        'module': refresh_operation.module,
                        'refresh_operation_id': refresh_operation.id,
                        'rollback_operation_id': rollback_operation.id,
                    },
                )
            except ModuleRefreshOperation.DoesNotExist:
                messages.error(request, 'Refresh operation not found.')
            except Exception as exc:
                messages.error(request, f'Rollback failed: {str(exc)}')
        else:
            messages.error(request, 'Invalid request intent.')
        return redirect('admin_panel:module_refresh_console')

    operations = ModuleRefreshOperation.objects.select_related('requested_by', 'rollback_of', 'rolled_back_by')[:30]
    modules = get_available_modules()

    context = {
        'active_tab': 'module_refresh',
        'modules': modules,
        'operations': operations,
    }
    return render(request, 'admin_panel/module_refresh_console.html', context)

import { routes } from './app.routes';
import { mlAdminGuard } from './features/categorization-ml/ml-admin.guard';

describe('administration routes', () => {
  const children = routes.find((r) => r.path === '' && r.children)?.children ?? [];

  it.each(['admin/console', 'admin/categorization-ml', 'admin/user-profiles', 'parametres', 'charger-donnees'])(
    '%s is reserved to the admin role',
    (path) => {
      expect(children.find((r) => r.path === path)?.canActivate).toContain(mlAdminGuard);
    },
  );
});

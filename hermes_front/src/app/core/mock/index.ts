import { adminMocks } from './mock-admin';
import { analyticsMocks } from './mock-analytics';
import { assistantMocks } from './mock-assistant';
import { auditMocks } from './mock-audit';
import { controlsMocks } from './mock-controls';
import { coreMocks } from './mock-core';
import { dashboardMocks } from './mock-dashboard';
import { evaluationsMocks } from './mock-evaluations';
import { executionsMocks } from './mock-executions';
import { loaderMocks } from './mock-loader';
import { MockRoute } from './mock-types';
import { planningMocks } from './mock-planning';
import { wizardMocks } from './mock-wizard';

/** First match wins: put specific paths before generic ones inside each area file. */
export const MOCK_ROUTES: MockRoute[] = [
  ...coreMocks,
  ...dashboardMocks,
  ...planningMocks,
  ...controlsMocks,
  ...executionsMocks,
  ...evaluationsMocks,
  ...auditMocks,
  ...analyticsMocks,
  ...wizardMocks,
  ...loaderMocks,
  ...adminMocks,
  ...assistantMocks,
];

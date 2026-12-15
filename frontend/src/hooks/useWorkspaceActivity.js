import { useEffect, useState } from 'react';
import { documentService } from '@/services/documents';
import { historyService } from '@/services/history';

function requireList(response) {
  const items = response?.data ?? response;
  if (!Array.isArray(items)) {
    throw new Error('Expected a workspace activity list');
  }
  return items;
}

export function useWorkspaceActivity(workspaceId) {
  const [activity, setActivity] = useState(null);

  useEffect(() => {
    if (!workspaceId) return;
    let cancelled = false;

    Promise.allSettled([
      documentService.getDocuments(workspaceId).then(requireList),
      historyService.getHistory(workspaceId).then(requireList),
    ]).then(([documents, history]) => {
      if (cancelled) return;
      setActivity({
        workspaceId,
        documents: documents.status === 'fulfilled' ? documents.value : null,
        history: history.status === 'fulfilled' ? history.value : null,
        hasError: documents.status === 'rejected' || history.status === 'rejected',
      });
    });

    return () => { cancelled = true; };
  }, [workspaceId]);

  if (activity?.workspaceId === workspaceId && activity) return activity;
  return { documents: null, history: null, hasError: false, isLoading: Boolean(workspaceId) };
}

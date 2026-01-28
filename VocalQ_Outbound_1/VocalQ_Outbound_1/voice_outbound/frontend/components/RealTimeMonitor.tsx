
import React, { useState, useEffect } from 'react';
import { api } from '../services/api';
import { COLORS } from '../constants';
import { CallMetric, TranscriptPart } from '../types';

const ITEMS_PER_PAGE = 20;

const RealTimeMonitor: React.FC = () => {
  const [calls, setCalls] = useState<CallMetric[]>([]);
  const [loading, setLoading] = useState(false);
  const [currentPage, setCurrentPage] = useState(1);
  const [fromDate, setFromDate] = useState('');
  const [toDate, setToDate] = useState('');
  const [sortField, setSortField] = useState<'timestamp' | 'duration' | 'status'>('timestamp');
  const [sortOrder, setSortOrder] = useState<'asc' | 'desc'>('desc');

  // Modal state
  const [selectedCall, setSelectedCall] = useState<CallMetric | null>(null);
  const [modalLoading, setModalLoading] = useState(false);

  // Set default dates (last 7 days)
  useEffect(() => {
    const today = new Date();
    const weekAgo = new Date(today);
    weekAgo.setDate(weekAgo.getDate() - 7);

    setToDate(today.toISOString().split('T')[0]);
    setFromDate(weekAgo.toISOString().split('T')[0]);
  }, []);

  // Fetch calls when dates change
  useEffect(() => {
    if (!fromDate || !toDate) return;

    const fetchCalls = async () => {
      setLoading(true);
      try {
        const data = await api.getCalls(0, 500, { fromDate, toDate });
        setCalls(data);
        setCurrentPage(1);
      } catch (e) {
        console.error('Failed to fetch calls:', e);
      } finally {
        setLoading(false);
      }
    };

    fetchCalls();
  }, [fromDate, toDate]);

  // Handle row click - fetch call details with transcript
  const handleRowClick = async (callId: string) => {
    setModalLoading(true);
    try {
      const details = await api.getCallDetails(callId);
      setSelectedCall(details);
    } catch (e) {
      console.error('Failed to fetch call details:', e);
    } finally {
      setModalLoading(false);
    }
  };

  // Sort calls
  const sortedCalls = [...calls].sort((a, b) => {
    let comparison = 0;
    switch (sortField) {
      case 'timestamp':
        comparison = new Date(a.timestamp).getTime() - new Date(b.timestamp).getTime();
        break;
      case 'duration':
        comparison = a.duration - b.duration;
        break;
      case 'status':
        comparison = a.status.localeCompare(b.status);
        break;
    }
    return sortOrder === 'desc' ? -comparison : comparison;
  });

  // Paginate
  const totalPages = Math.ceil(sortedCalls.length / ITEMS_PER_PAGE);
  const paginatedCalls = sortedCalls.slice(
    (currentPage - 1) * ITEMS_PER_PAGE,
    currentPage * ITEMS_PER_PAGE
  );

  // Stats
  const stats = {
    total: calls.length,
    completed: calls.filter(c => c.status === 'completed').length,
    missed: calls.filter(c => ['missed', 'no-answer', 'failed'].includes(c.status)).length,
    active: calls.filter(c => c.status === 'active').length,
  };

  const formatDuration = (seconds: number) => {
    if (!seconds) return '-';
    const mins = Math.floor(seconds / 60);
    const secs = seconds % 60;
    return mins > 0 ? `${mins}m ${secs}s` : `${secs}s`;
  };

  const formatDate = (timestamp: string) => {
    if (!timestamp) return '-';
    const date = new Date(timestamp);
    return date.toLocaleDateString('en-IN', {
      day: 'numeric',
      month: 'short',
      hour: '2-digit',
      minute: '2-digit'
    });
  };

  const getStatusColor = (status: string) => {
    switch (status) {
      case 'completed': return 'text-emerald-400 bg-emerald-500/10';
      case 'active': return 'text-cyan-400 bg-cyan-500/10';
      case 'missed':
      case 'no-answer':
      case 'failed': return 'text-rose-400 bg-rose-500/10';
      default: return 'text-slate-400 bg-slate-500/10';
    }
  };

  const handleSort = (field: 'timestamp' | 'duration' | 'status') => {
    if (sortField === field) {
      setSortOrder(sortOrder === 'asc' ? 'desc' : 'asc');
    } else {
      setSortField(field);
      setSortOrder('desc');
    }
  };

  const SortIcon = ({ field }: { field: string }) => (
    <svg
      className={`w-3 h-3 ml-1 inline transition-transform ${sortField === field ? 'text-violet-400' : 'text-slate-600'} ${sortField === field && sortOrder === 'asc' ? 'rotate-180' : ''}`}
      fill="none" stroke="currentColor" viewBox="0 0 24 24"
    >
      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M19 9l-7 7-7-7" />
    </svg>
  );

  return (
    <div className="space-y-6 animate-in fade-in duration-500 pb-24">
      {/* Header */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <h2 className="text-xl font-bold font-display text-white tracking-tight">Call History</h2>

        {/* Date Range Picker */}
        <div className="flex items-center gap-3 bg-slate-900/50 border border-white/10 p-2 rounded-xl">
          <div className="flex items-center gap-2">
            <label className="text-[10px] font-bold text-slate-500 uppercase">From</label>
            <input
              type="date"
              value={fromDate}
              onChange={(e) => setFromDate(e.target.value)}
              className="bg-slate-950 border border-white/10 rounded-lg px-3 py-1.5 text-xs text-white focus:outline-none focus:border-violet-500"
            />
          </div>
          <span className="text-slate-600">→</span>
          <div className="flex items-center gap-2">
            <label className="text-[10px] font-bold text-slate-500 uppercase">To</label>
            <input
              type="date"
              value={toDate}
              onChange={(e) => setToDate(e.target.value)}
              className="bg-slate-950 border border-white/10 rounded-lg px-3 py-1.5 text-xs text-white focus:outline-none focus:border-violet-500"
            />
          </div>
        </div>
      </div>

      {/* Stats Bar */}
      <div className="grid grid-cols-4 gap-3">
        <div className="glass p-4 rounded-xl border-white/5 text-center">
          <p className="text-[9px] font-black text-slate-500 uppercase tracking-widest mb-1">Total</p>
          <p className="text-2xl font-bold text-white">{stats.total}</p>
        </div>
        <div className="glass p-4 rounded-xl border-white/5 text-center">
          <p className="text-[9px] font-black text-slate-500 uppercase tracking-widest mb-1">Completed</p>
          <p className="text-2xl font-bold text-emerald-400">{stats.completed}</p>
        </div>
        <div className="glass p-4 rounded-xl border-white/5 text-center">
          <p className="text-[9px] font-black text-slate-500 uppercase tracking-widest mb-1">Missed</p>
          <p className="text-2xl font-bold text-rose-400">{stats.missed}</p>
        </div>
        <div className="glass p-4 rounded-xl border-white/5 text-center">
          <p className="text-[9px] font-black text-slate-500 uppercase tracking-widest mb-1">Active</p>
          <p className="text-2xl font-bold text-cyan-400">{stats.active}</p>
        </div>
      </div>

      {/* Table */}
      <div className="glass rounded-2xl border-white/5 overflow-hidden">
        {loading ? (
          <div className="p-12 text-center">
            <div className="inline-block w-8 h-8 border-2 border-violet-500 border-t-transparent rounded-full animate-spin mb-3"></div>
            <p className="text-sm text-slate-400">Loading calls...</p>
          </div>
        ) : calls.length === 0 ? (
          <div className="p-12 text-center">
            <svg className="w-12 h-12 mx-auto text-slate-600 mb-3" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="1.5" d="M3 5a2 2 0 012-2h3.28a1 1 0 01.948.684l1.498 4.493a1 1 0 01-.502 1.21l-2.257 1.13a11.042 11.042 0 005.516 5.516l1.13-2.257a1 1 0 011.21-.502l4.493 1.498a1 1 0 01.684.949V19a2 2 0 01-2 2h-1C9.716 21 3 14.284 3 6V5z" />
            </svg>
            <p className="text-slate-500">No calls found for this date range</p>
          </div>
        ) : (
          <>
            {/* Table Header */}
            <div className="grid grid-cols-12 gap-4 px-6 py-3 bg-slate-950/50 border-b border-white/5 text-[10px] font-black text-slate-500 uppercase tracking-widest">
              <div className="col-span-4">Phone Number</div>
              <div
                className="col-span-2 cursor-pointer hover:text-slate-300 transition-colors"
                onClick={() => handleSort('duration')}
              >
                Duration <SortIcon field="duration" />
              </div>
              <div
                className="col-span-2 cursor-pointer hover:text-slate-300 transition-colors"
                onClick={() => handleSort('status')}
              >
                Status <SortIcon field="status" />
              </div>
              <div
                className="col-span-3 cursor-pointer hover:text-slate-300 transition-colors"
                onClick={() => handleSort('timestamp')}
              >
                Date <SortIcon field="timestamp" />
              </div>
              <div className="col-span-1"></div>
            </div>

            {/* Table Body */}
            <div className="divide-y divide-white/5">
              {paginatedCalls.map((call) => (
                <div
                  key={call.id}
                  onClick={() => handleRowClick(call.id)}
                  className="grid grid-cols-12 gap-4 px-6 py-4 hover:bg-white/[0.02] transition-colors cursor-pointer group"
                >
                  <div className="col-span-4 flex items-center gap-3">
                    <div className="w-9 h-9 rounded-lg bg-slate-900 border border-white/5 flex items-center justify-center">
                      <svg className="w-4 h-4 text-slate-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M3 5a2 2 0 012-2h3.28a1 1 0 01.948.684l1.498 4.493a1 1 0 01-.502 1.21l-2.257 1.13a11.042 11.042 0 005.516 5.516l1.13-2.257a1 1 0 011.21-.502l4.493 1.498a1 1 0 01.684.949V19a2 2 0 01-2 2h-1C9.716 21 3 14.284 3 6V5z" />
                      </svg>
                    </div>
                    <span className="text-sm font-medium text-white">{call.caller}</span>
                  </div>
                  <div className="col-span-2 flex items-center">
                    <span className="text-sm font-mono text-slate-300">{formatDuration(call.duration)}</span>
                  </div>
                  <div className="col-span-2 flex items-center">
                    <span className={`text-[10px] font-bold uppercase px-2 py-1 rounded-md ${getStatusColor(call.status)}`}>
                      {call.status}
                    </span>
                  </div>
                  <div className="col-span-3 flex items-center">
                    <span className="text-sm text-slate-400">{formatDate(call.timestamp)}</span>
                  </div>
                  <div className="col-span-1 flex items-center justify-end">
                    <svg className="w-4 h-4 text-slate-600 group-hover:text-slate-400 transition-colors" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M9 5l7 7-7 7" />
                    </svg>
                  </div>
                </div>
              ))}
            </div>

            {/* Pagination */}
            {totalPages > 1 && (
              <div className="flex items-center justify-between px-6 py-4 bg-slate-950/50 border-t border-white/5">
                <p className="text-xs text-slate-500">
                  Showing {((currentPage - 1) * ITEMS_PER_PAGE) + 1} - {Math.min(currentPage * ITEMS_PER_PAGE, sortedCalls.length)} of {sortedCalls.length}
                </p>
                <div className="flex items-center gap-2">
                  <button
                    onClick={() => setCurrentPage(p => Math.max(1, p - 1))}
                    disabled={currentPage === 1}
                    className="px-3 py-1.5 text-xs font-bold text-slate-400 bg-slate-900 border border-white/10 rounded-lg hover:bg-slate-800 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
                  >
                    Previous
                  </button>
                  <div className="flex items-center gap-1">
                    {Array.from({ length: Math.min(5, totalPages) }, (_, i) => {
                      let pageNum;
                      if (totalPages <= 5) {
                        pageNum = i + 1;
                      } else if (currentPage <= 3) {
                        pageNum = i + 1;
                      } else if (currentPage >= totalPages - 2) {
                        pageNum = totalPages - 4 + i;
                      } else {
                        pageNum = currentPage - 2 + i;
                      }
                      return (
                        <button
                          key={pageNum}
                          onClick={() => setCurrentPage(pageNum)}
                          className={`w-8 h-8 text-xs font-bold rounded-lg transition-colors ${currentPage === pageNum
                            ? 'bg-violet-600 text-white'
                            : 'text-slate-400 hover:bg-slate-800'
                            }`}
                        >
                          {pageNum}
                        </button>
                      );
                    })}
                  </div>
                  <button
                    onClick={() => setCurrentPage(p => Math.min(totalPages, p + 1))}
                    disabled={currentPage === totalPages}
                    className="px-3 py-1.5 text-xs font-bold text-slate-400 bg-slate-900 border border-white/10 rounded-lg hover:bg-slate-800 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
                  >
                    Next
                  </button>
                </div>
              </div>
            )}
          </>
        )}
      </div>

      {/* Transcript Modal */}
      {(selectedCall || modalLoading) && (
        <>
          {/* Backdrop */}
          <div
            className="fixed inset-0 bg-black/60 backdrop-blur-sm z-50 animate-in fade-in duration-200"
            onClick={() => setSelectedCall(null)}
          />

          {/* Slide-over Panel */}
          <div className="fixed right-0 top-0 h-full w-full max-w-lg bg-slate-950 border-l border-white/10 z-50 animate-in slide-in-from-right duration-300 flex flex-col">
            {/* Header */}
            <div className="flex items-center justify-between p-6 border-b border-white/10">
              <h3 className="text-lg font-bold text-white">Call Details</h3>
              <button
                onClick={() => setSelectedCall(null)}
                className="p-2 hover:bg-white/10 rounded-lg transition-colors"
              >
                <svg className="w-5 h-5 text-slate-400" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M6 18L18 6M6 6l12 12" />
                </svg>
              </button>
            </div>

            {modalLoading ? (
              <div className="flex-1 flex items-center justify-center">
                <div className="inline-block w-8 h-8 border-2 border-violet-500 border-t-transparent rounded-full animate-spin"></div>
              </div>
            ) : selectedCall && (
              <>
                {/* Call Info */}
                <div className="p-6 border-b border-white/10 space-y-4">
                  <div className="flex items-center gap-4">
                    <div className="w-12 h-12 rounded-xl bg-violet-500/10 border border-violet-500/20 flex items-center justify-center">
                      <svg className="w-6 h-6 text-violet-400" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M3 5a2 2 0 012-2h3.28a1 1 0 01.948.684l1.498 4.493a1 1 0 01-.502 1.21l-2.257 1.13a11.042 11.042 0 005.516 5.516l1.13-2.257a1 1 0 011.21-.502l4.493 1.498a1 1 0 01.684.949V19a2 2 0 01-2 2h-1C9.716 21 3 14.284 3 6V5z" />
                      </svg>
                    </div>
                    <div>
                      <p className="text-lg font-bold text-white">{selectedCall.caller}</p>
                      <p className="text-xs text-slate-500">{formatDate(selectedCall.timestamp)}</p>
                    </div>
                  </div>

                  <div className="flex gap-3">
                    <div className="flex-1 bg-slate-900/50 rounded-xl p-3 text-center">
                      <p className="text-[9px] font-black text-slate-500 uppercase mb-1">Duration</p>
                      <p className="text-sm font-bold text-white">{formatDuration(selectedCall.duration)}</p>
                    </div>
                    <div className="flex-1 bg-slate-900/50 rounded-xl p-3 text-center">
                      <p className="text-[9px] font-black text-slate-500 uppercase mb-1">Status</p>
                      <p className={`text-sm font-bold ${getStatusColor(selectedCall.status).split(' ')[0]}`}>{selectedCall.status}</p>
                    </div>
                  </div>
                </div>

                {/* Transcript */}
                <div className="flex-1 overflow-y-auto p-6">
                  <h4 className="text-[10px] font-black text-slate-500 uppercase tracking-widest mb-4">Transcript</h4>

                  {!selectedCall.transcript || selectedCall.transcript.length === 0 ? (
                    <div className="text-center py-8">
                      <svg className="w-10 h-10 mx-auto text-slate-600 mb-2" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="1.5" d="M8 12h.01M12 12h.01M16 12h.01M21 12c0 4.418-4.03 8-9 8a9.863 9.863 0 01-4.255-.949L3 20l1.395-3.72C3.512 15.042 3 13.574 3 12c0-4.418 4.03-8 9-8s9 3.582 9 8z" />
                      </svg>
                      <p className="text-sm text-slate-500">No transcript available</p>
                    </div>
                  ) : (
                    <div className="space-y-4">
                      {selectedCall.transcript.map((item, index) => (
                        <div
                          key={index}
                          className={`flex ${item.speaker === 'ai' ? 'justify-start' : 'justify-end'}`}
                        >
                          <div
                            className={`max-w-[85%] rounded-2xl px-4 py-3 ${item.speaker === 'ai'
                                ? 'bg-slate-800 border border-white/5'
                                : 'bg-violet-600'
                              }`}
                          >
                            <p className={`text-[9px] font-black uppercase mb-1 ${item.speaker === 'ai' ? 'text-cyan-400' : 'text-violet-200'
                              }`}>
                              {item.speaker === 'ai' ? 'AI Agent' : 'Customer'}
                            </p>
                            <p className="text-sm text-white leading-relaxed">{item.text}</p>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </>
            )}
          </div>
        </>
      )}
    </div>
  );
};

export default RealTimeMonitor;

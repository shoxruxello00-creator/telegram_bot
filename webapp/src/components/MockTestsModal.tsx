import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ArrowLeft, ExternalLink, FileText, Headphones, BookOpen, PenTool, X } from 'lucide-react';
import { fetchMockTestsCatalog } from '../lib/api';
import { getTelegramWebApp, hapticImpact, hapticSelection } from '../lib/telegram';
import { useAppStore } from '../store/useAppStore';
import { LanguageCode, MockTestItem } from '../types/miniapp';

interface MockTestsModalProps {
  isAdmin: boolean;
}

const LABELS: Record<LanguageCode, Record<string, string>> = {
  uz: {
    header: '📝 MOCK TEST',
    prompt: '📚 Sizga qanday Mock Test kerak?',
    empty_cat: 'Hozircha ushbu turkumda Mock Test mavjud emas.',
    detail_info: 'Mock Test haqida batafsil ma’lumot olish uchun admin bilan bog‘laning.',
    your_id: '🆔 Sizning Telegram ID raqamingiz:',
    write_admin: '💬 ADMINGA YOZISH',
    back: '🔙 Orqaga',
    admin_hint: 'Admin: Mock Test qo‘shish va yuborish Telegram botdagi /admin paneli orqali amalga oshiriladi.',
  },
  ru: {
    header: '📝 MOCK TEST',
    prompt: '📚 Какой Mock Test вам нужен?',
    empty_cat: 'Пока в этой категории нет доступных Mock Test.',
    detail_info: 'Для получения подробной информации о Mock Test свяжитесь с администратором.',
    your_id: '🆔 Ваш Telegram ID:',
    write_admin: '💬 НАПИСАТЬ АДМИНУ',
    back: '🔙 Назад',
    admin_hint: 'Админ: Добавление и отправка Mock Test выполняются через /admin в Telegram боте.',
  },
  en: {
    header: '📝 MOCK TEST',
    prompt: '📚 Which Mock Test do you need?',
    empty_cat: 'There are no Mock Tests available in this category yet.',
    detail_info: 'To get more details about this Mock Test, please contact the admin.',
    your_id: '🆔 Your Telegram ID:',
    write_admin: '💬 CONTACT ADMIN',
    back: '🔙 Back',
    admin_hint: 'Admin: Upload and deliver Mock Tests directly via /admin in the Telegram bot.',
  },
};

const CAT_META: Record<string, { emoji: string; icon: React.ReactNode }> = {
  Reading: { emoji: '📖', icon: <BookOpen className="w-5 h-5 text-sky-400" /> },
  Writing: { emoji: '✍️', icon: <PenTool className="w-5 h-5 text-violet-400" /> },
  Listening: { emoji: '🎧', icon: <Headphones className="w-5 h-5 text-emerald-400" /> },
};

export const MockTestsModal: React.FC<MockTestsModalProps> = ({ isAdmin }) => {
  const { lang, closeModal } = useAppStore();
  const L = LABELS[lang] || LABELS.uz;

  const [selectedCategory, setSelectedCategory] = useState<string | null>(null);
  const [selectedTest, setSelectedTest] = useState<MockTestItem | null>(null);

  const { data, isLoading } = useQuery({
    queryKey: ['mock_tests_catalog'],
    queryFn: fetchMockTestsCatalog,
  });

  const categories = data?.categories || ['Reading', 'Writing', 'Listening'];
  const counts = data?.category_counts || {};
  const tests = data?.tests || [];
  const userId = data?.user_id || 0;
  const supportUrl = data?.support_url || 'https://t.me/n0omg';
  const supportUsername = data?.support_username || '@n0omg';

  const openAdminChat = () => {
    hapticImpact('medium');
    const tg = getTelegramWebApp();
    if (tg?.openTelegramLink) {
      tg.openTelegramLink(supportUrl);
    } else {
      window.open(supportUrl, '_blank', 'noopener,noreferrer');
    }
  };

  const categoryTests = selectedCategory
    ? tests.filter((t) => t.category === selectedCategory)
    : [];

  return (
    <div className="fixed inset-0 z-50 bg-voxy-bg/98 backdrop-blur-xl flex flex-col overflow-hidden">
      {/* Top Bar */}
      <div className="px-4 pt-3.5 pb-3 border-b border-voxy-border bg-voxy-secondary/90 flex items-center justify-between gap-2 shrink-0">
        <div className="flex items-center gap-2">
          {(selectedCategory || selectedTest) && (
            <button
              type="button"
              onClick={() => {
                hapticSelection();
                if (selectedTest) {
                  setSelectedTest(null);
                } else {
                  setSelectedCategory(null);
                }
              }}
              className="p-2 rounded-xl bg-voxy-card border border-voxy-border text-voxy-text"
            >
              <ArrowLeft className="w-4 h-4" />
            </button>
          )}
          <h2 className="text-base font-display font-bold text-voxy-text">
            {L.header}
          </h2>
        </div>
        <button
          type="button"
          onClick={() => {
            hapticImpact('light');
            closeModal();
          }}
          className="p-2 rounded-2xl bg-voxy-card border border-voxy-border text-voxy-muted hover:text-voxy-text"
        >
          <X className="w-5 h-5" />
        </button>
      </div>

      {/* Main Content */}
      <div className="flex-1 overflow-y-auto p-4 space-y-4">
        {isLoading ? (
          <div className="py-12 text-center text-sm text-voxy-muted">
            Loading...
          </div>
        ) : selectedTest ? (
          <div className="rounded-3xl bg-voxy-card border border-voxy-border p-5 space-y-4 shadow-lg">
            <div className="flex items-start gap-3">
              <div className="p-2.5 rounded-2xl bg-voxy-purple/15 text-voxy-purple shrink-0">
                <FileText className="w-6 h-6" />
              </div>
              <div>
                <p className="text-xs font-semibold uppercase tracking-wide text-voxy-muted">
                  {selectedTest.category}
                </p>
                <h3 className="text-base font-display font-bold text-voxy-text mt-0.5">
                  📄 Mock Test: {selectedTest.title}
                </h3>
              </div>
            </div>

            <p className="text-sm text-voxy-text/90 leading-relaxed">
              {L.detail_info}
            </p>

            <div className="rounded-2xl bg-voxy-bg border border-voxy-border p-3.5 space-y-2 text-sm">
              <div className="font-bold text-voxy-text">
                ADMIN: <span className="text-voxy-purple">{supportUsername}</span>
              </div>
              <div className="text-voxy-muted">
                {L.your_id}{' '}
                <span className="font-mono font-bold text-voxy-text">
                  {userId}
                </span>
              </div>
            </div>

            <div className="space-y-2.5 pt-1">
              <button
                type="button"
                onClick={openAdminChat}
                className="w-full py-3.5 px-4 rounded-2xl bg-gradient-to-r from-voxy-purple to-indigo-600 text-white font-bold text-sm flex items-center justify-center gap-2 shadow-lg"
              >
                <span>{L.write_admin}</span>
                <ExternalLink className="w-4 h-4" />
              </button>
              <button
                type="button"
                onClick={() => {
                  hapticSelection();
                  setSelectedTest(null);
                }}
                className="w-full py-3 px-4 rounded-2xl bg-voxy-bg border border-voxy-border text-voxy-text font-semibold text-sm"
              >
                {L.back}
              </button>
            </div>
          </div>
        ) : selectedCategory ? (
          <div className="space-y-3">
            <h3 className="text-sm font-bold text-voxy-text px-1">
              {CAT_META[selectedCategory]?.emoji || '📄'} {selectedCategory} Mock Test
            </h3>
            {categoryTests.length === 0 ? (
              <div className="rounded-3xl bg-voxy-card border border-voxy-border p-6 text-center text-sm text-voxy-muted">
                {L.empty_cat}
              </div>
            ) : (
              <div className="space-y-2.5">
                {categoryTests.map((t) => (
                  <button
                    key={t.id}
                    type="button"
                    onClick={() => {
                      hapticSelection();
                      setSelectedTest(t);
                    }}
                    className="w-full text-left p-4 rounded-2xl bg-voxy-card border border-voxy-border hover:border-voxy-purple/60 flex items-center justify-between gap-3 transition"
                  >
                    <div className="flex items-center gap-3 min-w-0">
                      <FileText className="w-5 h-5 text-voxy-purple shrink-0" />
                      <span className="text-sm font-semibold text-voxy-text truncate">
                        {t.title}
                      </span>
                    </div>
                  </button>
                ))}
              </div>
            )}
            <button
              type="button"
              onClick={() => {
                hapticSelection();
                setSelectedCategory(null);
              }}
              className="w-full py-3 px-4 rounded-2xl bg-voxy-card border border-voxy-border text-voxy-text font-semibold text-sm"
            >
              {L.back}
            </button>
          </div>
        ) : (
          <div className="space-y-3">
            <h3 className="text-base font-display font-bold text-voxy-text px-1">
              {L.prompt}
            </h3>

            <div className="space-y-2.5">
              {categories.map((cat) => {
                const cnt = counts[cat] ?? tests.filter((t) => t.category === cat).length;
                const meta = CAT_META[cat] || {
                  emoji: '📄',
                  icon: <FileText className="w-5 h-5 text-voxy-purple" />,
                };
                return (
                  <button
                    key={cat}
                    type="button"
                    onClick={() => {
                      hapticSelection();
                      setSelectedCategory(cat);
                    }}
                    className="w-full p-4 rounded-2xl bg-voxy-card border border-voxy-border hover:border-voxy-purple/60 flex items-center justify-between gap-3 transition"
                  >
                    <div className="flex items-center gap-3">
                      <div className="p-2.5 rounded-xl bg-voxy-bg border border-voxy-border">
                        {meta.icon}
                      </div>
                      <span className="text-sm font-bold text-voxy-text">
                        {meta.emoji} {cat}
                      </span>
                    </div>
                    <span className="px-2.5 py-1 rounded-full bg-voxy-bg border border-voxy-border text-xs font-bold text-voxy-muted">
                      {cnt}
                    </span>
                  </button>
                );
              })}
            </div>

            {isAdmin && (
              <div className="rounded-2xl bg-voxy-purple/10 border border-voxy-purple/30 p-3.5 text-xs text-voxy-text/90">
                {L.admin_hint}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
};

import React, { useMemo, useState, useEffect } from "react";
import { Check } from "lucide-react";
import api from '../api/index';
import { formatApiError } from '../errorMessage';
import EmailChangeVerify from '../EmailChangeVerify';
import { setToken } from '../authSession';

const emailRe = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export default function ApplyKOCPage({ onSubmit, onViewIntro }) {
    const user_id = localStorage.getItem('userId'); // 每次渲染重新讀取，避免登入前就被凍結
    const [displayName, setDisplayName] = useState("");
    const [email, setEmail] = useState("");
    // 這裡填的就是帳號的登入 Email，改掉要重新輸入密碼
    const [accountEmail, setAccountEmail] = useState("");
    const [emailPassword, setEmailPassword] = useState("");
    const [pendingEmail, setPendingEmail] = useState("");
    const emailChanged = Boolean(accountEmail) && email.trim().toLowerCase() !== accountEmail.trim().toLowerCase();
    const [fbUsername, setFbUsername] = useState("");
    const [fbUrl, setFbUrl] = useState("");
    const [igUsername, setIgUsername] = useState("");
    const [threadsUsername, setThreadsUsername] = useState("");
    const [igUrl, setIgUrl] = useState("");
    const [threadsUrl, setThreadsUrl] = useState("");

    const [touched, setTouched] = useState({
        displayName: false,
        email: false,
        fbUrl: false,
        igUsername: false,
        threadsUsername: false,
    });

    const [termsAccepted, setTermsAccepted] = useState(false);
    const [showTermsModal, setShowTermsModal] = useState(false);
    const [submitState, setSubmitState] = useState("idle");
    const [toast, setToast] = useState({ show: false, msg: "" });
    const [showSuccessModal, setShowSuccessModal] = useState(false);

    const showToast = (msg) => {
        setToast({ show: true, msg });
        window.clearTimeout(showToast._t);
        showToast._t = window.setTimeout(() => setToast({ show: false, msg: "" }), 2800);
    };

    const displayNameValid = displayName.trim().length >= 2;
    const emailValid = emailRe.test(email.trim());
    const hasAnySocial = !!(fbUsername.trim() || igUsername.trim() || threadsUsername.trim());

    const [applicationStatus, setApplicationStatus] = useState(null); // null | 'pending' | 'approved' | 'rejected'
    const [statusLoading, setStatusLoading] = useState(true);
    const [rejectReason, setRejectReason] = useState(null);

    useEffect(() => {
        const fetchStatus = async () => {
            const userId = localStorage.getItem("userId");
            if (!userId) {
                setStatusLoading(false);
                return;
            }
            try {
                const res = await api.get(`/koc/profile/getProfile?user_id=${userId}`);
                if (res.data.success) {
                    setApplicationStatus(res.data.approval_status);
                    setRejectReason(res.data.reject_reason);
                    setAccountEmail(res.data.email || "");
                    setEmail((current) => current || res.data.email || "");
                }
            } catch (err) {
                console.error("查詢申請狀態失敗", err);
            } finally {
                setStatusLoading(false);
            }
        };
        fetchStatus();
    }, []);

    const isPending = applicationStatus === 'pending';
    const isRejected = applicationStatus === 'rejected';

    const baseInputClass = "w-full rounded-xl md:rounded-2xl bg-gray-50 border border-transparent px-4 py-3 md:px-5 md:py-3.5 text-xs md:text-sm outline-none transition-all focus:bg-white focus:ring-2 focus:ring-slate-800 shadow-sm placeholder:text-gray-400";
    const errorInputClass = "border-red-300 bg-red-50 focus:ring-red-500";

    const inputClass = (isValid, isError) =>
        isError ? `${baseInputClass} ${errorInputClass}` : baseInputClass;

    const socialErrors = useMemo(() => !hasAnySocial, [hasAnySocial]);

    const handleSubmit = async () => {
        if (emailChanged && !emailPassword) {
            showToast("✗ 變更 Email 請輸入目前密碼");
            return;
        }
        setTouched({
            displayName: true,
            email: true,
            fbUrl: true,
            igUsername: true,
            threadsUsername: true,
        });

        let ok = true;
        let errorMsg = "";

        if (!displayNameValid || !emailValid) {
            errorMsg = "請填寫正確的顯示名稱(至少2字)與電子郵件";
            ok = false;
        }

        if (ok && !hasAnySocial) {
            errorMsg = "請至少填入一個社群帳號";
            ok = false;
        }

        if (ok && fbUsername.trim() && !fbUrl.trim()) {
            errorMsg = "填寫 FB 帳號後，請務必附上 FB 連結";
            ok = false;
        }

        if (ok && igUsername.trim() && !igUrl.trim()) {
            errorMsg = "填寫 IG 帳號後，請務必附上 IG 連結";
            ok = false;
        }

        if (ok && threadsUsername.trim() && !threadsUrl.trim()) {
            errorMsg = "填寫 Threads 帳號後，請務必附上 Threads 連結";
            ok = false;
        }

        if (ok && !termsAccepted) {
            errorMsg = "請勾選同意 KOC 條款";
            ok = false;
        }

        if (!ok) {
            showToast(errorMsg);
            return;
        }

        setSubmitState("submitting");
        try {
            const res = await api.post('/koc/apply', {
                user_id: user_id,
                name: displayName.trim(),
                email: email.trim(),
                ...(emailChanged ? { current_password: emailPassword } : {}),
                fb_account: fbUsername.trim() || '',
                fb_url: fbUrl.trim() || '',
                ig_account: igUsername.trim() || '',
                ig_url: igUrl.trim() || '',
                threads_account: threadsUsername.trim() || '',
                threads_url: threadsUrl.trim() || '',
            });

            if (res.data.success) {
                if (res.data.email_pending) setPendingEmail(res.data.email_pending);
                setSubmitState("success");
                setShowSuccessModal(true);
            } else {
                setSubmitState("idle");
                showToast("✗ " + (formatApiError(res.data.err) || '申請失敗，請稍後再試'));
            }
        } catch (err) {
            console.error('申請失敗', err);
            setSubmitState("idle");
            showToast("✗ " + (formatApiError(err.response?.data?.err) || "送出失敗，請稍後再試"));
        }
    };


    return (
        <div className="animate-in fade-in duration-500 max-w-3xl p-4 md:p-0 mx-auto pb-12">
            {pendingEmail && (
                <div className="mb-6">
                    <EmailChangeVerify
                        pendingEmail={pendingEmail}
                        onCancel={() => setPendingEmail("")}
                        onConfirm={async (code) => {
                            try {
                                const res = await api.post('/user/email/confirm', { user_id, code });
                                setToken("user", res.data.token);
                                setAccountEmail(res.data.email);
                                setEmail(res.data.email);
                                setPendingEmail("");
                                showToast("✓ Email 已變更");
                            } catch (err) {
                                throw new Error(formatApiError(err.response?.data?.err) || "驗證失敗，請稍後再試");
                            }
                        }}
                    />
                </div>
            )}
            <div className="mb-8 md:mb-10 flex flex-col gap-2">
                <h2 className="text-2xl md:text-[28px] font-display font-bold text-ink">我想成為 KOC</h2>
                {onViewIntro && (
                    <button
                        type="button"
                        onClick={onViewIntro}
                        className="w-fit text-[11px] md:text-xs font-bold text-gray-400 underline underline-offset-4 transition-colors hover:text-slate-800"
                    >
                        還不了解 KOC 計畫嗎？先看看簡介
                    </button>
                )}
            </div>

            {isPending && (
                <div className="mb-6 md:mb-8 rounded-xl md:rounded-2xl bg-amber-50 border border-amber-200 px-5 py-4 md:px-6 md:py-4 text-xs md:text-sm text-amber-700 font-bold leading-relaxed shadow-sm">
                    您的申請正在確認中，請耐心等候，確認期間無法重新提交。
                </div>
            )}

            {isRejected && (
                <div className="mb-6 md:mb-8 rounded-xl md:rounded-2xl bg-red-50 border border-red-200 px-5 py-4 md:px-6 md:py-4 text-xs md:text-sm text-red-700 leading-relaxed shadow-sm">
                    <p className="font-bold mb-1">您的申請未通過確認</p>
                    {rejectReason && <p className="text-red-600">原因：{rejectReason}</p>}
                    <p className="mt-2 text-[10px] md:text-xs text-red-500 font-bold">您可以修改資料後重新提交申請。</p>
                </div>
            )}

            <div className={isPending ? "opacity-50 pointer-events-none select-none" : ""}>

                {/* 基本資訊卡片 */}
                <div className="mb-6 md:mb-8 rounded-2xl md:rounded-3xl border border-gray-100 bg-white p-6 md:p-8 shadow-sm">
                    <h3 className="mb-5 md:mb-6 text-base md:text-lg font-bold text-slate-700">申請資料</h3>

                    <div className="grid grid-cols-1 gap-5 md:gap-6 md:grid-cols-2">
                        <div>
                            <label className="mb-1.5 md:mb-2 block text-[10px] md:text-xs font-bold tracking-wider text-gray-400 uppercase">顯示名稱</label>
                            <input
                                className={inputClass(displayNameValid && touched.displayName, touched.displayName && !displayNameValid)}
                                placeholder="請輸入顯示名稱"
                                value={displayName}
                                onChange={(e) => setDisplayName(e.target.value)}
                                onBlur={() => setTouched((p) => ({ ...p, displayName: true }))}
                            />
                        </div>

                        <div>
                            <label className="mb-1.5 md:mb-2 block text-[10px] md:text-xs font-bold tracking-wider text-gray-400 uppercase">電子郵件</label>
                            <input
                                type="email"
                                className={inputClass(emailValid && touched.email, touched.email && !emailValid && email.trim().length > 0)}
                                placeholder="請輸入聯絡信箱"
                                value={email}
                                onChange={(e) => setEmail(e.target.value)}
                                onBlur={() => setTouched((p) => ({ ...p, email: true }))}
                            />
                            {emailChanged && (
                                <input
                                    type="password"
                                    autoComplete="current-password"
                                    className={`${baseInputClass} mt-2`}
                                    placeholder="這是您的登入 Email，變更請輸入目前密碼"
                                    value={emailPassword}
                                    onChange={(e) => setEmailPassword(e.target.value)}
                                />
                            )}
                        </div>
                    </div>
                </div>

                {/* 社群帳號卡片 */}
                <div className="mb-6 md:mb-8 rounded-2xl md:rounded-3xl border border-gray-100 bg-white p-6 md:p-8 shadow-sm">
                    <div className="mb-4 md:mb-6 flex flex-col md:flex-row md:items-end justify-between">
                        <h3 className="text-base md:text-lg font-bold text-slate-700">社群帳號</h3>
                        <span className="text-[10px] md:text-xs font-bold text-red-400 mt-1.5 md:mt-0">*請至少填入一項（須為公開帳號）</span>
                    </div>
                    <p className="mb-5 md:mb-6 text-[11px] md:text-xs text-gray-400">提交後將由管理員確認您的社群帳號</p>
                    
                    <div className="grid grid-cols-1 gap-6 md:grid-cols-3">
                        {/* FB */}
                        <div>
                            <label className="mb-1.5 md:mb-2 block text-[10px] md:text-xs font-bold tracking-wider text-gray-400 uppercase">FB</label>
                            <input
                                className={inputClass(touched.fbUsername && fbUsername.trim().length > 0, touched.fbUsername && socialErrors && !hasAnySocial)}
                                placeholder="帳號名稱"
                                value={fbUsername}
                                onChange={(e) => setFbUsername(e.target.value)}
                                onBlur={() => setTouched((p) => ({ ...p, fbUsername: true }))}
                            />
                            <input
                                type="url"
                                className={`${baseInputClass} mt-2`}
                                placeholder="個人首頁網址"
                                value={fbUrl}
                                onChange={(e) => setFbUrl(e.target.value)}
                            />
                        </div>
                        {/* IG */}
                        <div>
                            <label className="mb-1.5 md:mb-2 block text-[10px] md:text-xs font-bold tracking-wider text-gray-400 uppercase">IG</label>
                            <input
                                className={inputClass(touched.igUsername && igUsername.trim().length > 0, touched.igUsername && socialErrors && !hasAnySocial)}
                                placeholder="@username"
                                value={igUsername}
                                onChange={(e) => setIgUsername(e.target.value)}
                                onBlur={() => setTouched((p) => ({ ...p, igUsername: true }))}
                            />
                            <input
                                className={`${baseInputClass} mt-2`}
                                placeholder="IG 個人頁面連結"
                                value={igUrl}
                                onChange={(e) => setIgUrl(e.target.value)}
                            />
                        </div>

                        {/* Threads */}
                        <div>
                            <label className="mb-1.5 md:mb-2 block text-[10px] md:text-xs font-bold tracking-wider text-gray-400 uppercase">THREADS</label>
                            <input
                                className={inputClass(touched.threadsUsername && threadsUsername.trim().length > 0, touched.threadsUsername && socialErrors && !hasAnySocial)}
                                placeholder="@username"
                                value={threadsUsername}
                                onChange={(e) => setThreadsUsername(e.target.value)}
                                onBlur={() => setTouched((p) => ({ ...p, threadsUsername: true }))}
                            />
                            <input
                                className={`${baseInputClass} mt-2`}
                                placeholder="Threads 個人頁面連結"
                                value={threadsUrl}
                                onChange={(e) => setThreadsUrl(e.target.value)}
                            />
                        </div>
                    </div>
                </div>

                {/* 同意條款與送出按鈕 */}
                <div className="flex flex-col md:flex-row items-start md:items-center justify-between mt-8 md:mt-10 gap-5 md:gap-6">
                    <div className="flex flex-wrap items-center gap-2 md:gap-3">
                        <button
                            type="button"
                            onClick={() => setTermsAccepted(!termsAccepted)}
                            className="flex items-center gap-2.5 md:gap-3 group"
                        >
                            <div className={`flex h-5 w-5 md:h-6 md:w-6 items-center justify-center rounded-lg border-2 transition-all ${termsAccepted ? 'border-slate-800 bg-slate-800' : 'border-gray-300 bg-white group-hover:border-slate-400'}`}>
                                {termsAccepted && <Check size={12} className="md:w-3.5 md:h-3.5 text-white" strokeWidth={3} />}
                            </div>
                            <span className="text-xs md:text-sm font-medium text-gray-500">
                                申請成為 KOC 代表您已同意
                            </span>
                        </button>
                        <button
                            type="button"
                            onClick={() => setShowTermsModal(true)}
                            className="text-xs md:text-sm font-bold text-slate-800 underline underline-offset-4 hover:text-black"
                        >
                            KOC 條款
                        </button>
                    </div>

                    <button
                        type="button"
                        onClick={handleSubmit}
                        disabled={submitState === "submitting"}
                        className={`w-full md:w-auto rounded-xl md:rounded-full px-8 md:px-10 py-3.5 md:py-4 text-xs md:text-sm font-bold text-white transition-all shadow-md ${submitState === "success" ? "bg-green-500 hover:bg-green-600" : "bg-black hover:bg-gray-800 active:scale-95"
                            } ${submitState === "submitting" ? "opacity-50 cursor-wait" : ""}`}
                    >
                        {submitState === "submitting" ? "資料傳送中..." : submitState === "success" ? "✓ 申請已送出" : "確認送出申請"}
                    </button>
                </div>

                <div
                    className={`fixed bottom-6 md:bottom-10 left-1/2 z-[999] w-max max-w-[calc(100vw-2rem)] text-center -translate-x-1/2 rounded-2xl md:rounded-full bg-slate-800 px-6 md:px-8 py-2.5 md:py-3.5 text-xs md:text-sm font-bold text-white transition-all duration-300 shadow-xl ${toast.show ? "opacity-100 translate-y-0" : "opacity-0 translate-y-10 pointer-events-none"
                        }`}
                >
                    {toast.msg}
                </div>
            </div>

            {/* KOC條款彈窗 */}
            {showTermsModal && (
                <div className="fixed inset-0 bg-black/50 backdrop-blur-sm flex items-center justify-center z-[1000] p-4">
                    <div className="bg-white rounded-2xl md:rounded-[2rem] p-6 md:p-8 max-w-lg w-full shadow-2xl max-h-[85vh] overflow-y-auto custom-scrollbar animate-in zoom-in-95 duration-200">
                        <h3 className="text-lg md:text-xl font-bold text-slate-900 mb-4 md:mb-6">KOC 合作條款</h3>
                        <div className="space-y-3 md:space-y-4 text-xs md:text-sm text-gray-600 leading-relaxed">
                            <p><strong className="text-slate-800">一、資格與確認</strong><br />
                            申請人須提供真實且公開之社群帳號資訊，平台將依申請內容進行人工確認，確認結果將於系統中通知。</p>

                            <p><strong className="text-slate-800">二、內容規範</strong><br />
                            KOC 於合作活動中發布之文案、圖片及連結，須符合平台與相關法規之規定，不得含有虛假、誇大或違法內容。</p>

                            <p><strong className="text-slate-800">三、優惠碼與分潤</strong><br />
                            KOC 使用平台核發之專屬優惠碼所產生之訂單，將依約定比例計算分潤，分潤明細將於「收益總覽」頁面顯示。</p>

                            <p><strong className="text-slate-800">四、帳號管理</strong><br />
                            平台保留因違反本條款、提供不實資訊或社群帳號無法公開查證等情況，暫停或終止 KOC 資格之權利。</p>

                            <p><strong className="text-slate-800">五、條款修訂</strong><br />
                            平台得依營運需要修訂本條款內容，修訂後將於系統中公告。</p>
                        </div>
                        <button
                            type="button"
                            onClick={() => setShowTermsModal(false)}
                            className="mt-6 md:mt-8 w-full rounded-xl md:rounded-full bg-black py-3 md:py-3.5 text-xs md:text-sm font-bold text-white transition-all hover:bg-gray-800"
                        >
                            我已閱讀
                        </button>
                    </div>
                </div>
            )}

            {/* 申請成功彈窗 */}
            {showSuccessModal && (
                <div className="fixed inset-0 bg-black/50 backdrop-blur-sm flex items-center justify-center z-[1000] p-4">
                    <div className="bg-white rounded-2xl md:rounded-[2rem] p-8 md:p-10 max-w-md w-full shadow-2xl text-center animate-in zoom-in-95 duration-200">
                        <div className="mx-auto mb-4 md:mb-6 flex h-14 w-14 md:h-16 md:w-16 items-center justify-center rounded-full bg-green-100">
                            <Check size={28} className="md:w-8 md:h-8 text-green-600" strokeWidth={3} />
                        </div>
                        <h3 className="mb-2 md:mb-3 text-lg md:text-xl font-bold text-slate-900">申請已送出</h3>
                        <p className="mb-6 md:mb-8 text-xs md:text-sm leading-relaxed text-gray-500">
                            您的 KOC 申請已成功送出，請等待平台確認。<br />
                            確認通過後，請重新登入即可進入 KOC 專屬功能。
                        </p>
                        <button
                            type="button"
                            onClick={() => {
                                setShowSuccessModal(false);
                                onSubmit?.();
                            }}
                            className="w-full rounded-xl md:rounded-full bg-black py-3 md:py-4 text-xs md:text-sm font-bold text-white transition-all hover:bg-gray-800 active:scale-95"
                        >
                            我知道了
                        </button>
                    </div>
                </div>
            )}
        </div>
    );
}
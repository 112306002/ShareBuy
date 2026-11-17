import React, { useEffect, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { getAdminVendorDetail, reviewAdminVendor, setAdminVendorShippingFeePayer } from '../api/platform';
import {
  ArrowLeft, FileText, Wallet, ShieldAlert, CheckCircle,
  AlertTriangle, Building2, Megaphone, Calendar, Package
} from 'lucide-react';
import { formatApiError } from '../errorMessage';
import { useToast } from '../vendor/components/ui/Toast';

export default function AdminVendorDetail() {
  const { toast } = useToast();
  const navigate = useNavigate();
  const { id } = useParams();

  const [vendor, setVendor] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const [showConfirmModal, setShowConfirmModal] = useState(false);
  const [savingShippingFeePayer, setSavingShippingFeePayer] = useState(false);

  // 出貨運費由誰付：廠商付的話消費者免運、廠商自己安排物流（廠商在自己的設定頁也能改）
  const handleShippingFeePayerChange = async (payer) => {
    if (!vendor || payer === vendor.shippingFeePayer) return;
    setSavingShippingFeePayer(true);
    try {
      await setAdminVendorShippingFeePayer({
        Admin_id: Number(localStorage.getItem('admin_id')),
        Vendor_id: vendor.id,
        shipping_fee_payer: payer,
      });
      setVendor((previous) => ({ ...previous, shippingFeePayer: payer }));
      toast.success(payer === 'vendor' ? '已改成廠商付運費，消費者下單免運' : '已改成消費者付運費');
    } catch (err) {
      toast.error(formatApiError(err.response?.data?.err) || '運費設定儲存失敗，請稍後再試。');
    } finally {
      setSavingShippingFeePayer(false);
    }
  };
  const [actionType, setActionType] = useState('');

  useEffect(() => {
    const fetchVendorDetail = async () => {
      try {
        setLoading(true);
        setError('');

        const response = await getAdminVendorDetail(id);
        const data = response.data;

        setVendor({
          id: data.vendor.Vendor_id,
          companyName: data.vendor.Company_name,
          contactName: data.vendor.Contact_name,
          email: data.vendor.Email,
          taxId: data.vendor.Tax_ID,
          status: data.vendor.Status,
          shippingFeePayer: data.vendor.Shipping_fee_payer || 'consumer',

          createdAt: data.vendor.Created_at
            ? new Date(data.vendor.Created_at).toLocaleDateString('zh-TW')
            : '-',

          walletId: data.wallet?.Wallet_id || null,
          balance: Number(data.wallet?.Balance_available || 0),

          campaigns: (data.campaigns || []).map((campaign) => ({
            campaignId: campaign.Campaign_id,
            name: campaign.Name,
            rewardType: campaign.Reward_type,

            startDate: campaign.Start_date
              ? new Date(campaign.Start_date).toLocaleDateString('zh-TW')
              : '-',

            endDate: campaign.End_date
              ? new Date(campaign.End_date).toLocaleDateString('zh-TW')
              : '-',

            status: campaign.Status,
          })),
        });
      } catch (err) {
        console.error('取得廠商詳細資料失敗：', err);
        setError(err.response?.data?.err || '取得廠商詳細資料失敗');
      } finally {
        setLoading(false);
      }
    };

    fetchVendorDetail();
  }, [id]);

  if (loading) {
    return (
      <div className="flex items-center justify-center min-h-[60vh]">
        <p className="text-muted font-bold text-sm">
          廠商資料載入中...
        </p>
      </div>
    );
  }

  if (!vendor) {
    return (
      <div className="flex flex-col items-center justify-center min-h-[60vh] animate-in fade-in p-4">
        <div className="w-14 h-14 sm:w-16 sm:h-16 bg-mist text-muted rounded-full flex items-center justify-center mb-4 border border-edge">
          <AlertTriangle size={24} />
        </div>
        <p className="text-ink font-bold text-base sm:text-lg mb-2">找不到廠商資料</p>
        <button onClick={() => navigate('/admin/vendors')} className="text-brand text-sm font-bold mt-4 hover:underline">返回列表</button>
      </div>
    );
  }

  const handleActionClick = (type) => {
    setActionType(type);
    setShowConfirmModal(true);
  };

  const executeAction = async () => {
    const adminId = localStorage.getItem('admin_id');

    if (!adminId) {
      toast.error('找不到管理員編號，請重新登入。');
      return;
    }

    let reviewStatus = '';
    if (actionType === 'approve') reviewStatus = 'approved';
    else if (actionType === 'reject') reviewStatus = 'rejected';
    else {
      toast.error('目前後端只支援核准或拒絕廠商申請。');
      return;
    }

    try {
      const response = await reviewAdminVendor({
        Admin_id: Number(adminId),
        Vendor_id: vendor.id,
        Status: reviewStatus,
        Action_reason: actionType === 'approve' ? '廠商資料確認無誤' : '廠商申請資料未通過確認',
      });

      if (!response.data.success) {
        toast.error(formatApiError(response.data.err) || '確認失敗');
        return;
      }

      setShowConfirmModal(false);
      toast.success(actionType === 'approve' ? `已核准【${vendor.companyName}】的廠商申請。` : `已拒絕【${vendor.companyName}】的廠商申請。`);
      navigate('/admin/vendors');
    } catch (error) {
      console.error('確認廠商失敗：', error);
      toast.error(error.response?.data?.err || '確認廠商失敗，請稍後再試。');
    }
  };

  return (
    <div className="max-w-5xl mx-auto space-y-4 sm:space-y-6 animate-in fade-in duration-500 relative pb-10">
      
      {/* 🟢 操作確認 Modal */}
      {showConfirmModal && (
        <div className="fixed inset-0 bg-ink/60 backdrop-blur-sm flex items-center justify-center z-50 p-4">
          <div className="bg-white rounded-[1.5rem] sm:rounded-[2rem] p-6 sm:p-10 max-w-sm w-full shadow-2xl animate-in zoom-in-95 duration-300 border border-edge">
            <div className={`w-12 h-12 sm:w-14 sm:h-14 rounded-full flex items-center justify-center mb-4 sm:mb-6 mx-auto ${
              actionType === 'suspend' || actionType === 'reject' ? 'bg-brand-soft text-brand' : 'bg-cream text-gold'
            }`}>
              {actionType === 'suspend' || actionType === 'reject' ? <ShieldAlert size={24} className="sm:w-7 sm:h-7" /> : <CheckCircle size={24} className="sm:w-7 sm:h-7" />}
            </div>
            <h3 className="text-xl sm:text-2xl font-display font-black text-ink text-center mb-2 sm:mb-3">
              {actionType === 'approve' && '確認核准入駐？'}
              {actionType === 'reject' && '確認退回申請？'}
              {actionType === 'suspend' && '確認停權此廠商？'}
              {actionType === 'reactivate' && '確認恢復權限？'}
            </h3>
            <p className="text-muted text-center text-xs sm:text-sm mb-6 sm:mb-8 font-medium leading-relaxed">
              即將對 <span className="font-bold text-ink">{vendor.companyName}</span> 執行此操作，系統將自動記錄操作日誌並發送通知。
            </p>
            <div className="flex gap-3 sm:gap-4">
              <button onClick={() => setShowConfirmModal(false)} className="flex-1 px-4 py-3 sm:py-3.5 bg-white border border-edge text-muted hover:text-ink hover:bg-mist rounded-xl font-bold transition-colors text-xs sm:text-sm">取消</button>
              <button onClick={executeAction} className={`flex-1 px-4 py-3 sm:py-3.5 text-white rounded-xl font-bold transition-all shadow-md text-xs sm:text-sm ${
                actionType === 'suspend' || actionType === 'reject' ? 'bg-[#D93025] hover:bg-[#B0241C]' : 'bg-brand hover:bg-brand-dark'
              }`}>確認執行</button>
            </div>
          </div>
        </div>
      )}

      {/* 🟢 頂部：橢圓白色返回按鈕 */}
      <button 
        onClick={() => navigate('/admin/vendors')} 
        className="inline-flex items-center gap-1.5 sm:gap-2 px-3 sm:px-4 py-1.5 sm:py-2 bg-white border border-edge text-muted hover:text-brand hover:border-brand shadow-sm hover:shadow-md rounded-full font-bold text-xs sm:text-sm transition-all mb-2 sm:mb-4 group w-fit"
      >
        <ArrowLeft size={16} className="w-3.5 h-3.5 sm:w-4 sm:h-4 transition-transform group-hover:-translate-x-0.5" /> 
        返回廠商列表
      </button>
      
      {/* 🟢 廠商卡片 */}
      <div className="bg-white rounded-[1.5rem] sm:rounded-[2rem] shadow-sm border border-edge p-5 sm:p-8 md:p-10 relative overflow-hidden">
        {/* 背景光暈 */}
        <div className="absolute top-0 right-0 w-40 h-40 md:w-64 md:h-64 bg-cream rounded-full mix-blend-multiply filter blur-[60px] md:blur-[80px] opacity-70"></div>

        {/* --- 廠商標題區 --- */}
        <div className="flex flex-col md:flex-row justify-between items-start md:items-center gap-6 md:gap-8 mb-6 sm:mb-8 md:mb-10 pb-6 sm:pb-8 md:pb-10 border-b border-edge relative z-10">
          <div className="flex flex-row items-center gap-4 sm:gap-6 w-full md:w-auto">
            <div className="w-16 h-16 sm:w-20 sm:h-20 md:w-24 md:h-24 bg-brand rounded-xl sm:rounded-[1.5rem] flex items-center justify-center text-white shadow-md border-2 sm:border-4 border-mist shrink-0">
              <Building2 className="w-8 h-8 sm:w-10 sm:h-10" strokeWidth={1.5} />
            </div>
            <div className="flex-1 min-w-0">
              <h2 className="text-xl sm:text-2xl md:text-3xl font-display font-black text-ink mb-1.5 sm:mb-2 truncate">{vendor.companyName}</h2>
              <div className="flex flex-wrap items-center gap-2 sm:gap-3">
                <span className="text-[9px] sm:text-[10px] font-sans font-bold bg-mist text-muted px-1.5 sm:px-2 py-1 rounded-md tracking-widest border border-edge">
                  ID: {vendor.id}
                </span>
                <span className={`text-[9px] sm:text-[10px] font-bold px-1.5 sm:px-2 py-1 rounded-md border tracking-widest ${
                  vendor.status === 'approved' ? 'bg-brand-soft text-brand border-brand/20' : 
                  vendor.status === 'pending' ? 'bg-cream text-gold border-gold/30' :
                  'bg-mist text-muted border-edge'
                }`}>
                  {vendor.status === 'approved' ? '🟢 已通過' : vendor.status === 'pending' ? '⏳ 待確認' : '⚫️ 已拒絕'}
                </span>
              </div>
            </div>
          </div>

          <div className="flex flex-row flex-wrap gap-2 sm:gap-3 w-full md:w-auto mt-2 md:mt-0">
            <button
              onClick={() => navigate(`/admin/products?vendor_id=${vendor.id}`)}
              className="flex-1 md:flex-none inline-flex items-center justify-center gap-1.5 px-4 sm:px-6 py-2.5 sm:py-3 bg-white border border-edge text-ink rounded-xl font-bold hover:border-brand hover:bg-cream transition-all text-xs sm:text-sm"
            >
              <Package size={14} /> 管理商品
            </button>
            <button
              onClick={() => navigate(`/admin/campaigns?vendor_id=${vendor.id}`)}
              className="flex-1 md:flex-none inline-flex items-center justify-center gap-1.5 px-4 sm:px-6 py-2.5 sm:py-3 bg-white border border-edge text-ink rounded-xl font-bold hover:border-brand hover:bg-cream transition-all text-xs sm:text-sm"
            >
              <Megaphone size={14} /> 管理活動
            </button>
            {vendor.status === 'pending' && (
              <>
                <button onClick={() => handleActionClick('approve')} className="flex-1 md:flex-none px-4 sm:px-6 py-2.5 sm:py-3 bg-brand text-white rounded-xl font-bold hover:bg-brand-dark transition-all shadow-md text-xs sm:text-sm">核准入駐</button>
                <button onClick={() => handleActionClick('reject')} className="flex-1 md:flex-none px-4 sm:px-6 py-2.5 sm:py-3 bg-white border border-edge text-brand rounded-xl font-bold hover:bg-brand-soft transition-colors text-xs sm:text-sm">退回申請</button>
              </>
            )}
            {vendor.status === 'approved' && (
              <button onClick={() => handleActionClick('suspend')} className="w-full md:w-auto px-4 sm:px-6 py-2.5 sm:py-3 bg-white border border-edge text-brand rounded-xl font-bold hover:bg-brand-soft transition-colors text-xs sm:text-sm">停權帳號</button>
            )}
            {vendor.status === 'rejected' && (
              <button onClick={() => handleActionClick('reactivate')} className="w-full md:w-auto px-4 sm:px-6 py-2.5 sm:py-3 bg-brand text-white rounded-xl font-bold hover:bg-brand-dark transition-all shadow-md text-xs sm:text-sm">恢復權限</button>
            )}
          </div>
        </div>

        {/* --- 基本資料 & 錢包狀態 --- */}
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6 sm:gap-8 md:gap-10 relative z-10 mb-8 sm:mb-10">
          <div className="min-w-0 space-y-4 sm:space-y-6">
            <h3 className="font-display font-bold text-lg sm:text-xl text-ink flex items-center gap-2">
              <FileText size={18} className="text-muted sm:w-5 sm:h-5" />
              企業聯絡資訊
            </h3>
            <div className="bg-mist rounded-xl sm:rounded-2xl p-4 sm:p-6 border border-edge space-y-3 sm:space-y-4">
              <div className="flex justify-between items-center gap-3">
                <span className="shrink-0 text-xs sm:text-sm font-bold text-muted">主要聯絡人</span>
                <span className="min-w-0 truncate text-right text-xs sm:text-sm font-bold text-ink" title={vendor.contactName || undefined}>{vendor.contactName}</span>
              </div>
              <div className="flex justify-between items-center gap-3">
                <span className="shrink-0 text-xs sm:text-sm font-bold text-muted">電子信箱</span>
                <span className="text-xs sm:text-sm font-bold text-ink truncate max-w-[150px] sm:max-w-xs text-right" title={vendor.email || undefined}>{vendor.email}</span>
              </div>
              <div className="flex justify-between items-center gap-3">
                <span className="shrink-0 text-xs sm:text-sm font-bold text-muted">統一編號</span>
                <span className="text-xs sm:text-sm font-bold text-ink">{vendor.taxId}</span>
              </div>
              <div className="flex justify-between items-center gap-3">
                <span className="shrink-0 text-xs sm:text-sm font-bold text-muted">出貨運費</span>
                <select
                  value={vendor.shippingFeePayer}
                  disabled={savingShippingFeePayer}
                  onChange={(e) => handleShippingFeePayerChange(e.target.value)}
                  className="min-w-0 rounded-lg border border-edge bg-white px-2 py-1 text-xs sm:text-sm font-bold text-ink outline-none focus:border-brand disabled:opacity-60"
                >
                  <option value="consumer">消費者付運費</option>
                  <option value="vendor">廠商付運費（消費者免運）</option>
                </select>
              </div>
              <div className="flex justify-between items-center pt-3 sm:pt-4 border-t border-edge border-dashed">
                <span className="text-xs sm:text-sm font-bold text-muted">註冊日期</span>
                <span className="text-xs sm:text-sm font-bold text-ink">{vendor.createdAt}</span>
              </div>
            </div>
          </div>
          
          <div className="min-w-0 space-y-4 sm:space-y-6">
            <h3 className="font-display font-bold text-lg sm:text-xl text-ink flex items-center gap-2">
              <Wallet size={18} className="text-brand sm:w-5 sm:h-5" />
              錢包與財務狀態
            </h3>
            <div className="bg-mist rounded-xl sm:rounded-2xl p-4 sm:p-6 border border-edge space-y-3 sm:space-y-4">
              <div className="flex justify-between items-center gap-3">
                <span className="shrink-0 text-xs sm:text-sm font-bold text-muted">廠商錢包編號</span>
                <span className="min-w-0 text-xs sm:text-sm font-bold text-ink truncate max-w-[120px] sm:max-w-none text-right" title={vendor.walletId || undefined}>{vendor.walletId || '未建立'}</span>
              </div>
              <div className="flex justify-between items-center gap-3">
                <span className="shrink-0 text-xs sm:text-sm font-bold text-muted">帳戶餘額</span>
                <span className="text-base sm:text-lg font-black text-brand">NT$ {vendor.balance?.toLocaleString() || 0}</span>
              </div>
              <div className="flex justify-between items-center pt-3 sm:pt-4 border-t border-edge border-dashed">
                <span className="text-xs sm:text-sm font-bold text-muted">錢包狀態</span>
                <span className="text-xs sm:text-sm font-bold text-ink">正常可用</span>
              </div>
            </div>
          </div>
        </div>

        {/* --- 活動紀錄 --- */}
        <div className="space-y-4 sm:space-y-6 relative z-10 pt-6 sm:pt-8 border-t border-edge">
          <h3 className="font-display font-bold text-lg sm:text-xl text-ink flex items-center gap-2">
            <Megaphone size={18} className="text-gold sm:w-5 sm:h-5" />
            進行中活動
          </h3>
          
          <div className="overflow-x-auto -mx-5 sm:mx-0 px-5 sm:px-0 custom-scrollbar pb-2 sm:pb-0">
            <table className="w-full min-w-[500px] text-left border-collapse bg-mist rounded-xl sm:rounded-2xl overflow-hidden border border-edge">
              <thead>
                <tr className="border-b border-edge">
                  <th className="px-4 sm:px-6 py-3 sm:py-4 text-[10px] sm:text-xs font-bold text-muted uppercase tracking-wider whitespace-nowrap">活動名稱</th>
                  <th className="px-4 sm:px-6 py-3 sm:py-4 text-[10px] sm:text-xs font-bold text-muted uppercase tracking-wider whitespace-nowrap">獎勵類型</th>
                  <th className="px-4 sm:px-6 py-3 sm:py-4 text-[10px] sm:text-xs font-bold text-muted uppercase tracking-wider whitespace-nowrap">活動走期</th>
                  <th className="px-4 sm:px-6 py-3 sm:py-4 text-[10px] sm:text-xs font-bold text-muted uppercase tracking-wider whitespace-nowrap">狀態</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-edge">
                {vendor.campaigns && vendor.campaigns.length > 0 ? (
                  vendor.campaigns.map((campaign) => (
                    <tr key={campaign.campaignId} className="hover:bg-white transition-colors">
                      <td className="px-4 sm:px-6 py-3 sm:py-4">
                        <div className="font-bold text-ink text-xs sm:text-sm whitespace-nowrap">{campaign.name}</div>
                        <div className="text-[10px] sm:text-xs text-muted mt-0.5 sm:mt-1">ID: {campaign.campaignId}</div>
                      </td>
                      <td className="px-4 sm:px-6 py-3 sm:py-4 text-xs sm:text-sm font-bold text-muted">
                        <span className="inline-block whitespace-nowrap bg-white border border-edge px-1.5 sm:px-2 py-0.5 sm:py-1 rounded-md">{campaign.rewardType}</span>
                      </td>
                      <td className="px-4 sm:px-6 py-3 sm:py-4 text-[10px] sm:text-xs font-bold text-muted whitespace-nowrap">
                        <div className="flex items-center gap-1"><Calendar size={12}/> {campaign.startDate}</div>
                        <div className="flex items-center gap-1 mt-0.5 sm:mt-1 text-ink">至 {campaign.endDate}</div>
                      </td>
                      <td className="px-4 sm:px-6 py-3 sm:py-4">
                        {/* 💡 這裡加上了 inline-block 與 whitespace-nowrap 確保文字不會換行 */}
                        <span className={`inline-block whitespace-nowrap text-[9px] sm:text-[10px] font-bold px-1.5 sm:px-2 py-1 rounded-md border tracking-widest uppercase ${
                          campaign.status === 'active' ? 'bg-brand-soft text-brand border-brand/20' : 'bg-edge text-muted'
                        }`}>
                          {campaign.status === 'active' ? '招募中' : '已結案'}
                        </span>
                      </td>
                    </tr>
                  ))
                ) : (
                  <tr>
                    <td colSpan="5" className="px-4 sm:px-6 py-6 sm:py-8 text-center text-xs sm:text-sm font-bold text-muted">
                      目前尚無任何活動紀錄
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>

      </div>
    </div>
  );
}
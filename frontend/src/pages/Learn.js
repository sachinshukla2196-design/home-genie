import React, { useEffect, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { BookOpen, ChevronDown } from "lucide-react";
import { PageHeader } from "@/components/PageHeader";
import { ActivationCard } from "@/components/ActivationCard";
import { useAuth } from "@/context/AuthContext";
import { useI18n } from "@/context/I18nContext";
import { API } from "@/lib/api";

/**
 * Learn: 13 plain-language tutorials (founder work order 2026-12-10, Part 10). Every statement describes what the app DOES today:
 *   programme = backend/hg_programme.py (approval, qualifying purchase) · 30% / 10% = backend/commission.py model v3 (rates live)
 *   purchase-winner rule and 15-day link window = backend/homegenie_sharing.py · badges = backend/badges.py (thresholds read live)
 *   rewards = backend/rewards.py (catalogue from the server; requests only when an admin has opened them)
 * There is no team, downline or recruitment topic. No video is linked: none has been made, so nothing is shown as playable.
 */
const R = "₹";

export function learnTopics(lang, x) {
  const hi = lang === "hi";
  const direct = x.direct ?? 30, referral = x.referral ?? 10;
  const T = (id, en, hin, pEn, pHi) => ({ id, t: hi ? hin : en, p: hi ? pHi : pEn });
  return [
    T("welcome", "1. Welcome to HOME GENIES", "1. होम जीनीज़ में स्वागत है", [
      "HOME GENIES is a marketplace for sarees, fashion, beauty and household products. Anyone can create an account and shop.",
      "A HomeGenie is someone whose application our team has assessed and approved, and who has then made a qualifying purchase. HomeGenies get a one-time benefit on that purchase and can share product links with people they know.",
      "HOME GENIES is not a team or recruitment scheme: inviting people never earns anything.",
    ], [
      "होम जीनीज़ साड़ी, फ़ैशन, ब्यूटी और घरेलू उत्पादों का बाज़ार है। कोई भी खाता बनाकर खरीदारी कर सकता है।",
      "होम जीनी वह है जिसके आवेदन का हमारी टीम ने आकलन कर उसे स्वीकृत किया है और जिसने फिर एक योग्य खरीद की है। होम जीनी को उस खरीद पर एक बार लाभ मिलता है और वह परिचितों के साथ उत्पाद लिंक शेयर कर सकती है।",
      "होम जीनीज़ कोई टीम या भर्ती योजना नहीं है: किसी को आमंत्रित करने से कभी कुछ नहीं मिलता।",
    ]),
    T("user-vs-hg", "2. Regular shopper or HomeGenie?", "2. सामान्य ग्राहक या होम जीनी?", [
      "A regular shopper browses, buys at the shown price and gets the offers available to customers, including when arriving through a HomeGenie's link.",
      `A HomeGenie also gets a one-time ${direct}% personal purchase benefit on their qualifying purchase, a ${referral}% commission on purchases through their product links, points, milestones and the rewards catalogue.`,
      "Creating an account alone does not make anyone a HomeGenie.",
    ], [
      "सामान्य ग्राहक उत्पाद देखता है, दिखाई गई कीमत पर खरीदता है और ग्राहकों के लिए उपलब्ध ऑफ़र पाता है, होम जीनी के लिंक से आने पर भी।",
      `होम जीनी को इसके अलावा अपनी योग्य खरीद पर एक बार ${direct}% व्यक्तिगत खरीद लाभ, अपने उत्पाद लिंक से हुई खरीदारी पर ${referral}% कमीशन, पॉइंट्स, उपलब्धियाँ और रिवॉर्ड सूची मिलती है।`,
      "केवल खाता बनाने से कोई होम जीनी नहीं बनता।",
    ]),
    T("activation", `3. Approval and your ${R}2,500 qualifying purchase`, `3. स्वीकृति और आपकी ${R}2,500 की योग्य खरीद`, [
      "Apply as a HomeGenie. Our team assesses your application and approves it; no purchase is needed to be approved, and nothing is automatic.",
      `After approval, your first personal purchase of ${R}2,500 or more in product value excluding GST (at our selling price, not the MRP) is your qualifying purchase. GST and delivery do not count, and several smaller orders are not added together. A purchase through another HomeGenie's link does not count.`,
      "When it is paid, product sharing opens. If it is refunded within the return window, withdrawals pause until a new qualifying purchase is paid; your links keep working meanwhile. Your cart shows the order's value excluding GST and how much more is needed.",
    ], [
      "होम जीनी के रूप में आवेदन करें। हमारी टीम आपके आवेदन का आकलन कर उसे स्वीकृत करती है; स्वीकृति के लिए कोई खरीद ज़रूरी नहीं, और कुछ भी अपने-आप नहीं होता।",
      `स्वीकृति के बाद, जीएसटी के बिना (हमारी बिक्री कीमत पर, एमआरपी पर नहीं) ${R}2,500 या उससे अधिक के उत्पाद मूल्य की आपकी पहली व्यक्तिगत खरीद आपकी योग्य खरीद है। जीएसटी और डिलीवरी नहीं गिने जाते, और कई छोटे ऑर्डर जोड़े नहीं जाते। किसी दूसरी होम जीनी के लिंक से की गई खरीद नहीं गिनी जाती।`,
      "भुगतान होने पर उत्पाद शेयरिंग खुल जाती है। यदि वह वापसी अवधि में रिफ़ंड होती है, तो नई योग्य खरीद का भुगतान होने तक निकासी रुकी रहती है; तब तक आपके लिंक काम करते रहते हैं। कार्ट में ऑर्डर का जीएसटी के बिना मूल्य और कितना और चाहिए, दिखता है।",
    ]),
    T("benefit", `4. Your one-time ${direct}% personal purchase benefit`, `4. आपका एक बार का ${direct}% व्यक्तिगत खरीद लाभ`, [
      `Your qualifying purchase earns ${direct}% of its product value excluding GST, credited as pending HomeGenie Points. Example: ${R}2,000 + ${R}100 GST gives ${R}600. You do not need to resell anything.`,
      "The points become available after delivery and the return window. If that purchase is refunded within the window, the benefit is not credited.",
      `It is paid once, on the first qualifying purchase only: later purchases of your own do not earn it again, and a purchase never earns both the ${direct}% and the ${referral}% commission. Nobody who invited you receives anything from it.`,
    ], [
      `आपकी योग्य खरीद पर जीएसटी के बिना उत्पाद मूल्य का ${direct}% लंबित होम जीनी पॉइंट्स के रूप में मिलता है। उदाहरण: ${R}2,000 + ${R}100 जीएसटी पर ${R}600। कुछ भी दोबारा बेचने की ज़रूरत नहीं।`,
      "डिलीवरी और वापसी अवधि के बाद पॉइंट्स उपलब्ध हो जाते हैं। यदि वह खरीद अवधि के भीतर रिफ़ंड होती है, तो लाभ नहीं दिया जाता।",
      `यह केवल पहली योग्य खरीद पर एक बार मिलता है: आपकी बाद की अपनी खरीद पर यह दोबारा नहीं मिलता, और किसी एक खरीद पर ${direct}% और ${referral}% कमीशन दोनों नहीं मिलते। आपको आमंत्रित करने वाले को इससे कुछ नहीं मिलता।`,
    ]),
    T("start", "5. How to browse and shop", "5. उत्पाद कैसे देखें और खरीदें", [
      "Open Shop, choose a category (Sarees, Fashion, Beauty, Household), open a product, choose a size or colour if offered, and add it to your cart.",
      "All prices include GST. Offers available to you appear on the home page. Promotional messages reach you only if you turn offers on in Notifications.",
      "Arriving through a HomeGenie's link does not change your price; the HomeGenie's commission is not added to what you pay.",
    ], [
      "दुकान खोलें, श्रेणी चुनें (साड़ी, फ़ैशन, ब्यूटी, घरेलू), उत्पाद खोलें, साइज़ या रंग हो तो चुनें, और कार्ट में डालें।",
      "सभी कीमतों में जीएसटी शामिल है। आपके लिए उपलब्ध ऑफ़र होम पेज पर दिखते हैं। प्रचार संदेश केवल तब मिलते हैं जब आपने सूचनाएँ पेज में ऑफ़र चालू किए हों।",
      "किसी होम जीनी के लिंक से आने पर भी आपकी कीमत वही रहती है; होम जीनी का कमीशन आपकी कीमत में नहीं जुड़ता।",
    ]),
    T("links", "6. How to create your product link", "6. अपना उत्पाद लिंक कैसे बनाएँ", [
      "In Share products, choose a product and tap Get my link. Each product has your own link and QR code; it does not show your member ID.",
      "Links work only while your HomeGenie role is active. You can find all your links again under My links.",
    ], [
      "'उत्पाद शेयर करें' में कोई उत्पाद चुनें और 'मेरा लिंक पाएँ' दबाएँ। हर उत्पाद का आपका अपना लिंक और QR कोड होता है; उसमें आपका सदस्य आईडी नहीं दिखता।",
      "लिंक तभी काम करते हैं जब आपकी होम जीनी भूमिका सक्रिय हो। 'मेरे लिंक' में आप अपने सभी लिंक फिर से देख सकती हैं।",
    ]),
    T("sharing", "7. Sharing on WhatsApp and social apps", "7. व्हाट्सऐप और सोशल ऐप पर शेयर करना", [
      "From the share window, tap WhatsApp or Facebook: the app opens and the post is shared only when you send it there. Instagram has no web share link, so the link is copied for a story sticker or your bio.",
      "Copying shows a confirmation only when the copy worked. You can also download the QR code.",
      "Share only with people who know you and want to hear from you. Never promise earnings or results.",
    ], [
      "शेयर विंडो से व्हाट्सऐप या फ़ेसबुक दबाएँ: ऐप खुलता है और पोस्ट तभी शेयर होती है जब आप वहाँ भेजें। इंस्टाग्राम का वेब शेयर लिंक नहीं है, इसलिए लिंक स्टोरी स्टिकर या बायो के लिए कॉपी होता है।",
      "कॉपी सफल होने पर ही पुष्टि दिखती है। आप QR कोड भी डाउनलोड कर सकती हैं।",
      "केवल उन्हीं से शेयर करें जो आपको जानते हैं और आपसे सुनना चाहते हैं। कमाई या परिणाम का वादा न करें।",
    ]),
    T("referral", `8. How the ${referral}% referral commission works`, `8. ${referral}% रेफ़रल कमीशन कैसे काम करता है`, [
      `When a customer's first paid purchase comes through your product link, you become that customer's HomeGenie and earn ${referral}% of the price before GST on that purchase and on their later eligible purchases.`,
      "A link counts for 15 days from when the customer opened it. A customer may open links from several HomeGenies; the purchase decides. Once a customer has made that first purchase, a link opened later never replaces you.",
      "Your own purchases through your own link do not count as referrals, and nobody who invited you receives part of your commission. You never see customers' names or contact details.",
    ], [
      `जब किसी ग्राहक की पहली भुगतान की गई खरीदारी आपके उत्पाद लिंक से होती है, तो आप उस ग्राहक की होम जीनी बन जाती हैं और उस खरीदारी व उसकी आगे की योग्य खरीदारी पर जीएसटी से पहले की कीमत का ${referral}% कमाती हैं।`,
      "लिंक ग्राहक के खोलने के समय से 15 दिन तक गिना जाता है। ग्राहक कई होम जीनी के लिंक खोल सकता है; खरीदारी तय करती है। पहली खरीदारी के बाद बाद में खोला गया कोई लिंक आपकी जगह नहीं लेता।",
      "अपने ही लिंक से अपनी खरीदारी रेफ़रल नहीं गिनी जाती, और आपको आमंत्रित करने वाले को आपके कमीशन का कोई हिस्सा नहीं मिलता। आपको ग्राहकों के नाम या संपर्क नहीं दिखते।",
    ]),
    T("tracking", "9. Tracking orders and earnings", "9. ऑर्डर और कमाई ट्रैक करना", [
      "Orders shows every order you placed and its delivery status. On your home page, Share & Earn shows link visits, purchases through your links and the commission on them.",
      "The Earnings tab in Share products shows your personal purchase benefit and your link commission separately, as pending, released and reversed.",
    ], [
      "'ऑर्डर' में आपके हर ऑर्डर और उसकी डिलीवरी स्थिति दिखती है। होम पेज पर 'शेयर करें और कमाएँ' में लिंक विज़िट, आपके लिंक से खरीदारी और उन पर कमीशन दिखता है।",
      "'उत्पाद शेयर करें' के 'कमाई' टैब में आपका व्यक्तिगत खरीद लाभ और लिंक कमीशन अलग-अलग, लंबित, जारी और वापस लिए गए के रूप में दिखते हैं।",
    ]),
    T("points", "10. How points work", "10. पॉइंट्स कैसे काम करते हैं", [
      "Your benefit and commission are credited as HomeGenie Points. My points on your home page shows available, pending, released, reversed, used-for-rewards and withdrawn points, with the full history.",
      "Pending points become available after delivery and the return window. You can use available points under the published withdrawal and reward rules.",
    ], [
      "आपका लाभ और कमीशन होम जीनी पॉइंट्स के रूप में जमा होता है। होम पेज पर 'मेरे पॉइंट्स' में उपलब्ध, लंबित, जारी, वापस लिए गए, रिवॉर्ड में उपयोग और निकाले गए पॉइंट्स पूरे इतिहास के साथ दिखते हैं।",
      "लंबित पॉइंट्स डिलीवरी और वापसी अवधि के बाद उपलब्ध होते हैं। उपलब्ध पॉइंट्स का उपयोग प्रकाशित निकासी और रिवॉर्ड नियमों के अनुसार कर सकती हैं।",
    ]),
    T("badges", "11. Bronze, Silver and Gold milestones", "11. ब्रॉन्ज़, सिल्वर और गोल्ड उपलब्धियाँ", [
      `Milestone levels follow the value (before GST) of paid purchases made through your own links this month${x.tiers ? `: ${x.tiers}` : ""}.`,
      "They are recognition only: they do not change your commission rate, add points or depend on a team or on inviting anyone.",
    ], [
      `उपलब्धि स्तर इस माह आपके अपने लिंक से हुई भुगतान की गई खरीदारी के मूल्य (जीएसटी से पहले) पर आधारित हैं${x.tiers ? `: ${x.tiers}` : ""}।`,
      "ये केवल मान्यता हैं: ये आपकी कमीशन दर नहीं बदलते, पॉइंट्स नहीं देते और किसी टीम या आमंत्रण पर निर्भर नहीं हैं।",
    ]),
    T("rewards", "12. Exploring and requesting rewards", "12. रिवॉर्ड देखना और माँगना", [
      "Rewards shows the catalogue with the points each item needs. Items marked Planned explain the programme and cannot be requested yet.",
      "When requests are open, you can ask for an available reward. Your points are set aside, our team reviews the request, and the points are used only when the reward is handed over; if it is not approved, they come back.",
      "If there is no catalogue, nothing is promised.",
    ], [
      "'रिवॉर्ड' में सूची और हर आइटम के लिए आवश्यक पॉइंट्स दिखते हैं। 'योजना में' वाले आइटम कार्यक्रम समझाते हैं और अभी माँगे नहीं जा सकते।",
      "अनुरोध खुलने पर आप उपलब्ध रिवॉर्ड माँग सकती हैं। आपके पॉइंट्स अलग रखे जाते हैं, हमारी टीम समीक्षा करती है, और रिवॉर्ड सौंपे जाने पर ही पॉइंट्स उपयोग होते हैं; स्वीकृत न होने पर वे लौट आते हैं।",
      "यदि कोई सूची नहीं है, तो कुछ भी वादा नहीं है।",
    ]),
    T("tips", "13. Getting help", "13. सहायता पाना", [
      "For any order, payment, delivery or account question, open the Support page. Our team replies there.",
    ], [
      "किसी भी ऑर्डर, भुगतान, डिलीवरी या खाते के प्रश्न के लिए सहायता पेज खोलें। हमारी टीम वहीं जवाब देती है।",
    ]),
  ];
}

export default function Learn() {
  const { lang } = useI18n();
  const { user } = useAuth();
  const { hash } = useLocation();
  const [x, setX] = useState({});
  useEffect(() => {
    API.get("/settings/public").then(({ data }) => setX((v) => ({ ...v, direct: data.commission_direct_pct, referral: data.commission_referral_pct }))).catch(() => {});
    if (user?.role === "distributor") {
      API.get("/dashboard").then(({ data }) => {
        const tiers = (data.badge?.tiers || []).map((b) => `${b.name} ${R}${Number(b.sales).toLocaleString("en-IN")}`).join(" · ");
        setX((v) => ({ ...v, tiers }));
      }).catch(() => {});
    }
  }, [user?.role]);
  const list = learnTopics(lang, x);
  const open = (hash || "").replace("#", "");
  const customer = user?.role === "customer";
  const hi = lang === "hi";
  return (
    <div className="mx-auto max-w-3xl space-y-5" data-testid="learn-page">
      <PageHeader title={hi ? "सीखें" : "Learn"} subtitle={hi ? "13 सरल गाइड: खरीदारी, होम जीनी बनना, शेयर करना, लाभ और कमीशन, पॉइंट्स, उपलब्धियाँ और रिवॉर्ड।" : "13 simple guides: shopping, becoming a HomeGenie, sharing, benefit and commission, points, milestones and rewards."} icon={BookOpen} />
      {customer && <p className="hg-card p-4 text-sm text-muted2" data-testid="learn-customer-note">{hi ? "आपका ग्राहक खाता है। होम जीनी विषय केवल होम जीनी खातों पर लागू होते हैं।" : "You have a customer account. The HomeGenie topics apply only to HomeGenie accounts."}</p>}
      <nav aria-label={hi ? "विषय" : "Topics"} className="flex flex-wrap gap-2" data-testid="learn-toc">
        {list.map((tp) => <a key={tp.id} href={`#${tp.id}`} className="hg-tile rounded-full px-3 py-1.5 text-xs font-medium text-ink">{tp.t}</a>)}
      </nav>
      {list.map((tp) => (
        <details key={tp.id} id={tp.id} open={open ? open === tp.id : tp.id === "welcome"} className="hg-card group p-5" data-testid={`learn-${tp.id}`}>
          <summary className="flex cursor-pointer list-none items-center justify-between gap-3 font-display text-lg font-semibold text-ink">
            <h2>{tp.t}</h2><ChevronDown size={18} aria-hidden className="shrink-0 transition-transform group-open:rotate-180" />
          </summary>
          <div className="mt-3 space-y-2 text-sm text-muted2">
            {tp.p.map((line, i) => <p key={i}>{line}</p>)}
            {tp.id === "activation" && user?.role === "distributor" && <div className="pt-2"><ActivationCard compact /></div>}
            {tp.id === "links" && user?.role === "distributor" && <Link to="/app/studio" className="inline-block pt-1 font-medium text-hg-violet dark:text-hg-lavender">{hi ? "उत्पाद शेयर करें खोलें" : "Open Share products"}</Link>}
            {tp.id === "rewards" && user?.role === "distributor" && <Link to="/app/rewards" className="inline-block pt-1 font-medium text-hg-violet dark:text-hg-lavender">{hi ? "रिवॉर्ड खोलें" : "Open rewards"}</Link>}
            {tp.id === "tips" && <Link to="/legal/support" className="inline-block pt-1 font-medium text-hg-violet dark:text-hg-lavender">{hi ? "सहायता" : "Support"}</Link>}
          </div>
        </details>
      ))}
    </div>
  );
}

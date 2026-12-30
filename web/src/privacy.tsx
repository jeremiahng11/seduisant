/* Privacy Notice under Malaysia's Personal Data Protection Act 2010 (PDPA), in English and Bahasa Malaysia
   (s.7(3) asks for both), plus Simplified Chinese. The same file is used by the console / staff app and the client app. Company and contact
   details come from Settings → Privacy (/api/privacy). Have the company's adviser review the wording before launch. */
import { useEffect, useState } from "react";
import { api } from "./api";

type Lang = "en" | "ms" | "zh";
type Section = { h: string; p?: string[]; li?: string[] };

const T: Record<Lang, { title: string; intro: (c: string) => string; who: string; clients: Section[]; staff: Section[]; shared: Section[]; contact: string; staffHead: string; clientHead: string; updated: string; switch: string; all: string; back: string; staffNote: string; ask: string }> = {
  en: {
    title: "Privacy Notice",
    intro: (c) => `${c} ("we") respects your privacy. This notice explains, as required by the Personal Data Protection Act 2010, what personal data we collect through our app, booking and outlet systems, why we use it, who we share it with, and your rights.`,
    who: "Who we are",
    clientHead: "For our clients",
    clients: [
      { h: "What we collect", li: [
        "Your name, mobile number, email, gender, date of birth and preferred outlet.",
        "Your bookings, treatments, packages and sessions, products bought, invoices, payments, refunds and balances.",
        "Treatment and skin notes our beauticians record so they can treat you safely, and your confirmations of treatments done.",
        "Records carried over from our previous system (past sales, payments and treatments). We did not carry over IC or passport numbers, addresses, race, religion or marital status.",
        "If you ask for an e-Invoice: the tax details you give us (TIN, MyKad / passport / business number, address).",
        "Technical data: the device you sign in with, passkey (Face ID / fingerprint) registrations and push-notification tokens. We never receive your fingerprint or face.",
      ] },
      { h: "Why we use it", li: [
        "To book and remind you of appointments, provide treatments, and keep your package and session balances.",
        "To bill you, take payment, refund, and issue receipts and e-Invoices (LHDN MyInvois).",
        "To keep you and our staff safe and to handle questions and complaints.",
        "To meet our legal duties (tax, accounting, consumer protection).",
        "To send you offers and news, only if you agree. You can say no or change your mind at any time, at an outlet or by contacting us.",
      ] },
      { h: "Payments", p: ["Online payments are handled by Stripe. We do not see or keep your full card number; we keep the payment reference, the amount and, at the outlet, the card type, bank and approval code from the terminal slip."] },
    ],
    staffHead: "For our staff",
    staff: [
      { h: "What we collect", li: [
        "Employment details: name, mobile, role, outlet, roster, leave, commission and sales credited to you.",
        "Attendance: the time and outlet of each clock-in and clock-out, the phone you clock in with, your location at the moment you scan (to check you are at the outlet) and, if the company turns it on, a selfie.",
        "Payroll: salary, allowances, statutory numbers (EPF, SOCSO, tax), your MyKad or passport number (stored encrypted, used only in the EPF, PERKESO and LHDN files) and the last 4 digits of your bank account.",
      ] },
      { h: "Why we use it", li: [
        "To run rosters, attendance, leave, commission and payroll, and to pay EPF, SOCSO, EIS, LINDUNG 24 Jam, HRD Corp and PCB as the law requires.",
        "Location is checked only when you scan to clock in or out; we do not track you at other times.",
      ] },
    ],
    shared: [
      { h: "Who we share it with", li: [
        "Service providers that run the system for us: Render (hosting, in Singapore), Stripe (online payments), Apple and Google (push notifications) and our email / SMS provider. They may only use it to provide their service to us.",
        "Government bodies where the law requires: LHDN (e-Invoices, PCB), KWSP, PERKESO and HRD Corp.",
        "Our outlets and HQ staff who need it for their work. Access is limited by role and every change is logged.",
        "We do not sell your personal data.",
      ] },
      { h: "Transfer outside Malaysia", p: ["Our servers are in Singapore, and some providers above may process data in other countries. We use providers that protect personal data to a standard comparable with the PDPA."] },
      { h: "How long we keep it", p: ["As long as you are a client or staff member, and afterwards for as long as tax, accounting and employment laws require (generally 7 years for financial and payroll records). Then we delete or anonymise it."] },
      { h: "Security", p: ["Data is sent over encrypted connections, passwords and sensitive numbers are stored encrypted or hashed, access depends on each person's role, refunds and other sensitive actions need a PIN or HQ approval, and every change is recorded in an audit log."] },
      { h: "Your rights", li: [
        "Ask for a copy of the personal data we hold about you, and ask us to correct it.",
        "Withdraw consent for marketing at any time.",
        "Ask us to limit how we use your data, or to close your account. Some records must be kept by law even after an account is closed.",
        "Make a complaint to us, or to the Personal Data Protection Commissioner of Malaysia.",
        "Giving us your data is voluntary, but without your name and mobile number we cannot book appointments or keep your packages.",
      ] },
    ],
    contact: "Contact us about your personal data",
    updated: "Last updated",
    switch: "Bahasa Malaysia",
    all: "For everyone", back: "Back", staffNote: "Staff: see the full notice in the staff app.", ask: "Ask at any of our outlets.",
  },
  ms: {
    title: "Notis Privasi",
    intro: (c) => `${c} ("kami") menghormati privasi anda. Notis ini menerangkan, seperti yang dikehendaki oleh Akta Perlindungan Data Peribadi 2010, data peribadi yang kami kumpul melalui aplikasi, sistem tempahan dan cawangan kami, tujuan penggunaannya, pihak yang menerimanya dan hak anda.`,
    who: "Siapa kami",
    clientHead: "Untuk pelanggan",
    clients: [
      { h: "Data yang kami kumpul", li: [
        "Nama, nombor telefon bimbit, e-mel, jantina, tarikh lahir dan cawangan pilihan anda.",
        "Tempahan, rawatan, pakej dan sesi, produk yang dibeli, invois, bayaran, bayaran balik dan baki anda.",
        "Catatan rawatan dan kulit yang direkod oleh juruterapi kami supaya rawatan selamat, dan pengesahan rawatan anda.",
        "Rekod daripada sistem lama kami (jualan, bayaran dan rawatan terdahulu). Kami tidak memindahkan nombor KP atau pasport, alamat, bangsa, agama atau status perkahwinan.",
        "Jika anda meminta e-Invois: butiran cukai yang anda berikan (TIN, MyKad / pasport / nombor perniagaan, alamat).",
        "Data teknikal: peranti yang digunakan untuk log masuk, pendaftaran passkey (Face ID / cap jari) dan token pemberitahuan. Kami tidak menerima cap jari atau wajah anda.",
      ] },
      { h: "Tujuan penggunaan", li: [
        "Untuk menempah dan mengingatkan temujanji, memberi rawatan, dan menyimpan baki pakej dan sesi anda.",
        "Untuk mengebil, menerima bayaran, membuat bayaran balik, dan mengeluarkan resit dan e-Invois (LHDN MyInvois).",
        "Untuk keselamatan anda dan kakitangan kami serta mengendalikan pertanyaan dan aduan.",
        "Untuk mematuhi undang-undang (cukai, perakaunan, perlindungan pengguna).",
        "Untuk menghantar tawaran dan berita, hanya jika anda bersetuju. Anda boleh menolak atau menukar keputusan pada bila-bila masa di cawangan atau dengan menghubungi kami.",
      ] },
      { h: "Bayaran", p: ["Bayaran dalam talian dikendalikan oleh Stripe. Kami tidak melihat atau menyimpan nombor kad penuh anda; kami menyimpan rujukan bayaran, jumlah dan, di cawangan, jenis kad, bank dan kod kelulusan daripada slip terminal."] },
    ],
    staffHead: "Untuk kakitangan",
    staff: [
      { h: "Data yang kami kumpul", li: [
        "Butiran pekerjaan: nama, telefon, jawatan, cawangan, jadual tugas, cuti, komisen dan jualan yang dikreditkan kepada anda.",
        "Kehadiran: masa dan cawangan setiap daftar masuk dan keluar, telefon yang digunakan, lokasi anda ketika mengimbas (untuk memastikan anda di cawangan) dan, jika diaktifkan oleh syarikat, swafoto.",
        "Gaji: gaji, elaun, nombor berkanun (KWSP, PERKESO, cukai), nombor MyKad atau pasport anda (disimpan secara tersulit, hanya untuk fail KWSP, PERKESO dan LHDN) dan 4 digit terakhir akaun bank anda.",
      ] },
      { h: "Tujuan penggunaan", li: [
        "Untuk jadual tugas, kehadiran, cuti, komisen dan gaji, dan untuk membayar KWSP, PERKESO, SIP, LINDUNG 24 Jam, HRD Corp dan PCB seperti dikehendaki undang-undang.",
        "Lokasi hanya disemak ketika anda mengimbas untuk daftar masuk atau keluar; kami tidak menjejak anda pada masa lain.",
      ] },
    ],
    shared: [
      { h: "Pihak yang menerima data", li: [
        "Pembekal perkhidmatan yang menjalankan sistem untuk kami: Render (pelayan, di Singapura), Stripe (bayaran dalam talian), Apple dan Google (pemberitahuan) serta pembekal e-mel / SMS kami. Mereka hanya boleh menggunakannya untuk memberi perkhidmatan kepada kami.",
        "Badan kerajaan apabila dikehendaki undang-undang: LHDN (e-Invois, PCB), KWSP, PERKESO dan HRD Corp.",
        "Kakitangan cawangan dan HQ yang memerlukannya untuk tugas mereka. Akses dihadkan mengikut peranan dan setiap perubahan direkodkan.",
        "Kami tidak menjual data peribadi anda.",
      ] },
      { h: "Pemindahan ke luar Malaysia", p: ["Pelayan kami di Singapura, dan sesetengah pembekal di atas mungkin memproses data di negara lain. Kami menggunakan pembekal yang melindungi data peribadi pada tahap setanding dengan APDP."] },
      { h: "Tempoh simpanan", p: ["Selagi anda pelanggan atau kakitangan kami, dan selepas itu selama yang dikehendaki oleh undang-undang cukai, perakaunan dan pekerjaan (biasanya 7 tahun untuk rekod kewangan dan gaji). Kemudian data dipadam atau dijadikan tanpa nama."] },
      { h: "Keselamatan", p: ["Data dihantar melalui sambungan tersulit, kata laluan dan nombor sensitif disimpan secara tersulit, akses bergantung kepada peranan setiap orang, bayaran balik dan tindakan sensitif lain memerlukan PIN atau kelulusan HQ, dan setiap perubahan direkodkan dalam log audit."] },
      { h: "Hak anda", li: [
        "Meminta salinan data peribadi anda yang kami simpan, dan meminta kami membetulkannya.",
        "Menarik balik persetujuan untuk pemasaran pada bila-bila masa.",
        "Meminta kami mengehadkan penggunaan data anda, atau menutup akaun anda. Sesetengah rekod mesti disimpan mengikut undang-undang walaupun selepas akaun ditutup.",
        "Membuat aduan kepada kami, atau kepada Pesuruhjaya Perlindungan Data Peribadi Malaysia.",
        "Memberikan data adalah secara sukarela, tetapi tanpa nama dan nombor telefon anda kami tidak dapat membuat tempahan atau menyimpan pakej anda.",
      ] },
    ],
    contact: "Hubungi kami mengenai data peribadi anda",
    updated: "Kemas kini terakhir",
    switch: "English",
    all: "Untuk semua", back: "Kembali", staffNote: "Kakitangan: lihat notis penuh dalam aplikasi kakitangan.", ask: "Tanya di mana-mana cawangan kami.",
  },
  zh: {
    title: "隐私声明",
    intro: (c) => `${c}（“我们”）尊重您的隐私。根据《2010 年个人资料保护法令》（PDPA）的要求，本声明说明我们通过应用程序、预约和分店系统收集哪些个人资料、使用目的、与谁共享，以及您的权利。`,
    who: "我们是谁",
    clientHead: "致我们的客户",
    clients: [
      { h: "我们收集的资料", li: [
        "您的姓名、手机号码、电邮、性别、出生日期和常去分店。",
        "您的预约、疗程、配套与疗程次数、购买的产品、发票、付款、退款和余额。",
        "美容师为安全进行疗程而记录的疗程与皮肤备注，以及您对已完成疗程的确认。",
        "从旧系统转入的记录（以往的销售、付款和疗程）。我们没有转入身份证或护照号码、地址、种族、宗教或婚姻状况。",
        "如您要求电子发票：您提供的税务资料（TIN、MyKad / 护照 / 商业登记号码、地址）。",
        "技术资料：您登录所用的设备、通行密钥（Face ID / 指纹）登记和推送通知令牌。我们从不接收您的指纹或面部数据。",
      ] },
      { h: "使用目的", li: [
        "为您预约及提醒、提供疗程，并记录您的配套和疗程余额。",
        "开账单、收款、退款，以及开具收据和电子发票（LHDN MyInvois）。",
        "保障您和员工的安全，并处理查询和投诉。",
        "履行我们的法律责任（税务、会计、消费者保护）。",
        "仅在您同意时向您发送优惠和资讯。您可随时在分店或联系我们拒绝或更改决定。",
      ] },
      { h: "付款", p: ["线上付款由 Stripe 处理。我们不会看到或保存您的完整卡号；我们保存付款参考号、金额，以及分店刷卡终端单据上的卡类型、银行和批准码。"] },
    ],
    staffHead: "致我们的员工",
    staff: [
      { h: "我们收集的资料", li: [
        "雇佣资料：姓名、手机、职位、分店、排班、假期、佣金及计入您名下的销售。",
        "考勤：每次上下班打卡的时间和分店、打卡所用的手机、扫描时的位置（以确认您在分店内），以及公司开启时的自拍。",
        "薪资：薪金、津贴、法定号码（EPF、SOCSO、税号）、您的 MyKad 或护照号码（加密保存，仅用于 EPF、PERKESO 和 LHDN 文件）及银行账户末 4 位数字。",
      ] },
      { h: "使用目的", li: [
        "安排排班、考勤、假期、佣金和薪资，并依法缴纳 EPF、SOCSO、EIS、LINDUNG 24 Jam、HRD Corp 和 PCB。",
        "仅在您扫描上下班打卡时检查位置；其他时间我们不会追踪您。",
      ] },
    ],
    shared: [
      { h: "与谁共享", li: [
        "为我们运行系统的服务供应商：Render（服务器，位于新加坡）、Stripe（线上付款）、Apple 和 Google（推送通知）及我们的电邮 / 短信供应商。他们只能为向我们提供服务而使用资料。",
        "法律要求时的政府机构：LHDN（电子发票、PCB）、KWSP、PERKESO 和 HRD Corp。",
        "工作上需要的分店和总部员工。访问权限按角色限制，每项更改都会记录。",
        "我们不会出售您的个人资料。",
      ] },
      { h: "转移至马来西亚境外", p: ["我们的服务器位于新加坡，上述部分供应商可能在其他国家处理资料。我们选用的供应商对个人资料的保护水平与 PDPA 相当。"] },
      { h: "保存期限", p: ["在您作为客户或员工期间，以及之后税务、会计和雇佣法律要求的期限内（财务和薪资记录一般为 7 年）。之后我们会删除或匿名化。"] },
      { h: "安全", p: ["资料通过加密连接传输，密码和敏感号码以加密或哈希方式保存，访问权限视每个人的角色而定，退款等敏感操作需要 PIN 或总部批准，每项更改都记录在审计记录中。"] },
      { h: "您的权利", li: [
        "要求获取我们所持有的您的个人资料副本，并要求更正。",
        "随时撤回营销同意。",
        "要求我们限制资料的使用，或关闭您的账户。部分记录即使在账户关闭后仍须依法保存。",
        "向我们或马来西亚个人资料保护专员投诉。",
        "提供资料属自愿，但没有您的姓名和手机号码，我们无法为您预约或保存您的配套。",
      ] },
    ],
    contact: "就您的个人资料联系我们",
    updated: "最后更新",
    switch: "English",
    all: "致所有人", back: "返回", staffNote: "员工：请在员工应用中查看完整声明。", ask: "请到我们任何一家分店询问。",
  },
};

function Block({ s }: { s: Section }) {
  return (
    <section style={{ marginBottom: 14 }}>
      <h3 style={{ fontSize: 16, margin: "0 0 6px" }}>{s.h}</h3>
      {s.p?.map((x) => <p key={x} style={{ margin: "0 0 6px", lineHeight: 1.55 }}>{x}</p>)}
      {s.li && <ul style={{ margin: 0, paddingLeft: 20, lineHeight: 1.55 }}>{s.li.map((x) => <li key={x}>{x}</li>)}</ul>}
    </section>
  );
}

export function PrivacyNotice({ show = "all" }: { show?: "all" | "clients" }) {
  const [lang, setLang] = useState<Lang>(() => {
    try { if (localStorage.getItem("lang") === "zh") return "zh"; } catch { /* ignore */ }
    return (navigator.language || "").toLowerCase().startsWith("ms") ? "ms" : "en";
  });
  const [c, setC] = useState<any>({});
  useEffect(() => { api("/privacy").then((r: any) => setC(r.values || {})).catch(() => {}); }, []);
  const t = T[lang];
  const company = c.company || "Séduisant";
  return (
    <div data-no-translate style={{ maxWidth: 760, margin: "0 auto", padding: "24px 18px 60px", color: "#2b3238", fontSize: 15 }}>
      <div style={{ display: "flex", alignItems: "center", gap: 12, marginBottom: 8 }}>
        <h1 style={{ fontSize: 26, margin: 0, flex: 1 }}>{t.title}</h1>
        <span style={{ display: "inline-flex", gap: 2, padding: 2, border: "1px solid #d9cfc8", borderRadius: 999 }}>
          {(["en", "ms", "zh"] as Lang[]).map((k) => <button key={k} type="button" onClick={() => setLang(k)}
            style={{ border: "none", borderRadius: 999, padding: "4px 10px", fontSize: 12, fontWeight: 600, cursor: "pointer",
              background: lang === k ? "#2b3238" : "transparent", color: lang === k ? "#fff" : "#2b3238" }}>{{ en: "EN", ms: "BM", zh: "中文" }[k]}</button>)}
        </span>
      </div>
      {c.updated && <div style={{ color: "#8a9399", fontSize: 13, marginBottom: 12 }}>{t.updated}: {c.updated}</div>}
      <p style={{ lineHeight: 1.55 }}>{t.intro(company)}</p>
      <h2 style={{ fontSize: 20, margin: "22px 0 10px" }}>{t.clientHead}</h2>
      {t.clients.map((s) => <Block key={s.h} s={s} />)}
      {show === "all" && <><h2 style={{ fontSize: 20, margin: "22px 0 10px" }}>{t.staffHead}</h2>{t.staff.map((s) => <Block key={s.h} s={s} />)}</>}
      <h2 style={{ fontSize: 20, margin: "22px 0 10px" }}>{t.all}</h2>
      {t.shared.map((s) => <Block key={s.h} s={s} />)}
      <section style={{ background: "#f7eeea", borderRadius: 14, padding: 16, marginTop: 10 }}>
        <h3 style={{ fontSize: 16, margin: "0 0 6px" }}>{t.contact}</h3>
        <div style={{ lineHeight: 1.6 }}>
          <b>{company}</b>{c.registration_no && <> ({c.registration_no})</>}<br />
          {c.officer && <>{c.officer}<br /></>}
          {c.address && <>{c.address}<br /></>}
          {c.email && <><a href={`mailto:${c.email}`}>{c.email}</a><br /></>}
          {c.phone && <>{c.phone}<br /></>}
          {!c.email && !c.phone && <span style={{ color: "#8a9399" }}>{t.ask}</span>}
        </div>
      </section>
      {show === "clients" && <p style={{ color: "#8a9399", fontSize: 13, marginTop: 16 }}>{t.staffNote}</p>}
      <p style={{ marginTop: 18 }}><a href="#" onClick={(e) => { e.preventDefault(); history.length > 1 ? history.back() : (location.href = "/"); }}>← {t.back}</a></p>
    </div>
  );
}

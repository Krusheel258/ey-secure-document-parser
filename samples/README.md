# Realistic synthetic samples

Layouts and wording copy real Indian documents; every name, address, number and amount is invented.
Aadhaar numbers are 12 random digits that FAIL the Verhoeff checksum (checked with Presidio's own validator),
so none can be a real Aadhaar. PANs only follow the AAAAA9999A shape. `expected.json` holds the exact values
printed on each page (dates YYYY-MM-DD, amounts as plain decimals, names without honorifics).

| File | Imitates |
|---|---|
| msedcl_specimen_style.pdf | MSEDCL "Bill of Supply" specimen: consumer box left, BILL DATE / DUE DATE box right, dd-Mon-yyyy dates, wheeling + FAC + round-off lines |
| aeml_grid_style.pdf | Adani Electricity Mumbai "know your bill": grid with the label ABOVE the value, dd/mm/yy bill period, FAC + wheeling so fixed+energy+taxes != total |
| bescom_print_style.pdf | BESCOM printed bill: RR No. + Account ID (consumer number = Account ID), Location Code, "Net Amt Due" |
| tnpdcl_bimonthly_style.pdf | TNPDCL/TANGEDCO bi-monthly LT bill: Service Connection No. (region-section-dist-service), LA1A, zero fixed charges and tax |
| tsspdcl_spot_bill_photo.png | TSSPDCL spot-billing thermal slip, photographed: abbreviated labels (USC No, EC, FC, CC, ED), tilted, grey, specks; billing period = reading dates |
| tn_sale_deed_realistic.pdf | Tamil Nadu sale deed: e-stamp page, Thiru/Tmt, VENDOR/PURCHASER, Survey + Patta No., extent in Cents, SRO endorsement |
| ka_kraya_patra_realistic.pdf | Karnataka Kraya Patra: 2 sellers, Sri/Smt, acres-guntas, Hobli, boundaries listed East-West-North-South, Kaveri-style document number |
| ts_sale_deed_realistic.pdf | Telangana sale deed: VENDOR/VENDEE, Mandal, Square Yards, boundaries without "by" |
| gazette_part2_notification.pdf | Gazette of India Extraordinary Part II-3(ii): Ministry, S.O. number (= reference_number), F. No., signing officer |
| gazette_part4_change_of_name.pdf | Gazette Part IV change-of-name notice by a private citizen (S/o, residing at) |
| newspaper_title_notice.pdf | Newspaper title-verification PUBLIC NOTICE: seller, address, survey no., advocate + phone; advocate is not an issuing authority (null) |
| rental_agreement_negative.pdf | Hard negative: rental agreement with parties, Aadhaar, deposit; must come out UNKNOWN |

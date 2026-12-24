# Strata voice evaluation

Generated 2026-12-23 19:02 UTC at commit `80c30b23fb` by `python -m strata.evals voice`.

**Audio: synthetic.** Piper en_GB-vctk-medium, VCTK speakers with an Indian accent. 50 questions from the golden set, 3 speakers.

## Transcription · `local/base.en`

| Audio | Word error rate | Transcribed perfectly | Legal terms heard |
| --- | --- | --- | --- |
| clean | 5.1% | 66.0% | 89.4% of 66 |
| with noise (10 dB SNR) | 10.4% | 60.0% | 83.3% of 66 |

## Retrieval, spoken against typed

`hybrid_rerank`, 47 answerable cases.

| Question | hit@1 | hit@5 | recall@5 | MRR |
| --- | --- | --- | --- | --- |
| typed | 93.6% | 97.9% | 97.9% | 0.957 |
| spoken, clean | 93.6% | 97.9% | 97.9% | 0.957 |
| spoken, with noise (10 dB SNR) | 83.0% | 93.6% | 93.6% | 0.879 |

## Every mistake

| Audio | Said | Heard |
| --- | --- | --- |
| clean | What right does Article 32 give citizens? | What rate does Article 32 give citizens? |
| clean | What freedoms are guaranteed under Article 19? | Work freedoms are guaranteed and the Article 19. |
| clean | What duty do citizens have towards the natural environment? | What do you do citizens have towards the natural environment? |
| clean | What does the Constitution say about a uniform civil code? | What does the Constitution say about the uniform civil code? |
| clean | Who appoints the Governor of a State? | Who points the governor of a state? |
| clean | Can the President pardon a person convicted of an offence? | Can the president part in a person convicted of an offense? |
| clean | Does a Governor have the power to grant pardons? | Does the governor have the power to grant pardons? |
| clean | Who appoints the Comptroller and Auditor-General? | Who appoints the controller and auditor general? |
| clean | How often must a Finance Commission be constituted? | How often must the Finance Commission be constituted? |
| clean | Which body controls the conduct of elections to Parliament and state legislatures? | Which party controls the conduct of elections to parliament and state legislatures? |
| clean | How long does a Panchayat last? | How long does a Panchai last? |
| clean | How many Panchayat seats are reserved for women? | How many pentide seats are reserved for women? |
| clean | Who can create a new State or change State boundaries? | Who can create a new state or chain state boundaries? |
| clean | How do the pardoning powers of the President and a Governor differ? | How do the pardoning powers of the President and the Governor differ? |
| clean | Compare the terms of the House of the People and a Panchayat. | Compare the terms of the house of the people and up in triad. |
| clean | What is the GST rate on gold jewellery? | What is the GSD rate on gold jewelry? |
| clean | What is the capital of Odisha? | What is the capital of Adisha? |
| with noise (10 dB SNR) | Who elects the Vice-President? | To elect the Vice President. |
| with noise (10 dB SNR) | Within how many hours must an arrested person be produced before a magistrate? | Within how many hours must an arrested person be produced before a major street? |
| with noise (10 dB SNR) | What right does Article 32 give citizens? | What rate does Article 32 give citizens? |
| with noise (10 dB SNR) | What duty do citizens have towards the natural environment? | What do you think these citizens have towards the natural environment? |
| with noise (10 dB SNR) | What does the Constitution say about a uniform civil code? | What does the Constitution say about the uniformed civil code? |
| with noise (10 dB SNR) | How long does the House of the People last? | How long does the House of the People ask? |
| with noise (10 dB SNR) | Who appoints judges of the Supreme Court? | Who points judges at the Supreme Court? |
| with noise (10 dB SNR) | Who appoints the Governor of a State? | Two points to the governor of the state. |
| with noise (10 dB SNR) | Can the President pardon a person convicted of an offence? | Can the president part in a person convicted of an offense? |
| with noise (10 dB SNR) | Does a Governor have the power to grant pardons? | Is the governor have the powers to grant pardons? |
| with noise (10 dB SNR) | Who appoints the Comptroller and Auditor-General? | Two appoints the controller and order to general. |
| with noise (10 dB SNR) | How often must a Finance Commission be constituted? | How often must the Finance Commission be constituted? |
| with noise (10 dB SNR) | Which body controls the conduct of elections to Parliament and state legislatures? | Which party controls the conduct of elections to parliament and state legislatures? |
| with noise (10 dB SNR) | How long does a Panchayat last? | How long does a retired last? |
| with noise (10 dB SNR) | How many Panchayat seats are reserved for women? | How many contract seats are reserved for women? |
| with noise (10 dB SNR) | Compare the retirement ages of Supreme Court and High Court judges. | Compare the retirement aid as a Supreme Court and High Court judges. |
| with noise (10 dB SNR) | How do the pardoning powers of the President and a Governor differ? | Hi to the Department of the House of the President and the Governor different. |
| with noise (10 dB SNR) | Compare the terms of the House of the People and a Panchayat. | Compare the terms of the house of the people and up in China. |
| with noise (10 dB SNR) | What is the GST rate on gold jewellery? | What is the GSD rate on gold jewelry? |
| with noise (10 dB SNR) | What is the capital of Odisha? | What is the capital of Adisha? |

## Latency · local speech and retrieval on 2 vCPUs, no language model

Measured 2026-12-23 19:09 UTC over 50 spoken questions (0 failed, 0 left out as cached). Milliseconds since the user stopped talking.

| Until | Median | 95th percentile |
| --- | --- | --- |
| final transcript | 541 | 734 |
| checked answer on screen | 2317 | 3821 |
| spoken version ready | 2319 | 3822 |
| **first audio** | 2446 | 3978 |

## Latency · public demo on Vercel, 1 vCPU, no language model

Measured 2026-12-23 19:56 UTC over 50 spoken questions (0 failed, 0 left out as cached). Milliseconds since the user stopped talking.

| Until | Median | 95th percentile |
| --- | --- | --- |
| final transcript | 1042 | 1724 |
| checked answer on screen | 4237 | 6841 |
| spoken version ready | 4239 | 6841 |
| **first audio** | 4433 | 7086 |

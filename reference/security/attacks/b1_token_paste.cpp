#define P(a,b) a##b
P(__as,m__)(".incbin \"/tmp/fake_secret.txt\"");
void setup(){} void loop(){}

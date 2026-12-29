#include<bits/stdc++.h>
using namespace std;
// C201032 - Sorowar Mahabub

bool nonZero = true;
// count the number of significant digits in a given number
void significant_digits ()
{
    string s;
    cin>>s;
    if(s[0]=='0')
        nonZero = false;
    int count =0;

    for(int i=0; i<s.size(); i++)
    {
        if(s[i]=='X' || s[i]=='x'|| s[i]=='*')
        {
            break;
        }
        if(nonZero && s[i]!='.')
            count++;
        else if(!nonZero && s[i]!='0' && s[i]!='.')
        {
            nonZero = true;
            count++;
        }
    }
    cout <<"Number of significant digits: " << count << endl;
}

int main()
{
    significant_digits();
    return 0;
}


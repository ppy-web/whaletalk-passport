package cn.whaletalk.passport

import android.content.SharedPreferences
import android.security.keystore.*
import android.util.Base64
import java.security.KeyStore
import javax.crypto.*
import javax.crypto.spec.GCMParameterSpec

internal object Secret {
    private const val NAME="whaletalk.pair.local"
    private fun key():javax.crypto.SecretKey {
        val store=KeyStore.getInstance("AndroidKeyStore").apply{load(null)}
        val old=store.getKey(NAME,null) as? javax.crypto.SecretKey
        if(old!=null)return old
        return KeyGenerator.getInstance("AES","AndroidKeyStore").apply {
            init(KeyGenParameterSpec.Builder(NAME,KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build())
        }.generateKey()
    }
    fun read(prefs:SharedPreferences):String?{
        val data=Base64.decode(prefs.getString("pin",null)?:return null,Base64.NO_WRAP)
        val cipher=Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE,key(),GCMParameterSpec(128,data,0,12))
        return String(cipher.doFinal(data,12,data.size-12),Charsets.UTF_8)
    }
    fun write(prefs:SharedPreferences,pin:String){
        val cipher=Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE,key())
        val data=cipher.iv+cipher.doFinal(pin.toByteArray())
        prefs.edit().putString("pin",Base64.encodeToString(data,Base64.NO_WRAP)).apply()
    }
}
